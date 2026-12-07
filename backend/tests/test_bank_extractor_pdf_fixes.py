import unittest
from decimal import Decimal
from unittest.mock import MagicMock, patch

from app.engine.bank_extractor import extract_transactions_from_pdf


SAMPLE_ITAU_PDF_TEXT = """
Itaú Empresas
Razão Social: J.ALVES VERISSIMO INDUSTRIA COMERCIO E IMPORTACAO LTDA
Agência: 0910 Conta: 0099122-3
Período: 01/11/2026 a 30/11/2026
Data Lançamentos Razão Social CNPJ/CPF Valor (R$) Saldo (R$)
31/10/2026 SALDO ANTERIOR 2.109,43
03/11/2026 TAR C/C SISPAG -2,85
03/11/2026 RES APLIC AUT MAIS 2,82
RENDIMENTOS REND PAGO APLIC
03/11/2026 0,03
AUT MAIS
03/11/2026 SALDO TOTAL DISPONÍVEL DIA 2.106,61
03/11/2026 SALDO MOVIMENTAÇÃO CONTA 1,00
03/11/2026 SALDO APLIC. AUT. 2.105,61
04/11/2026 TAR/CUSTAS COBRANCA -6,88
04/11/2026 APL APLIC AUT MAIS -26.180,10
04/11/2026 BOLETO RECEBIDO 04/11S 26.186,98
04/11/2026 SALDO TOTAL DISPONÍVEL DIA 28.286,71
04/11/2026 SALDO MOVIMENTAÇÃO CONTA 1,00
04/11/2026 SALDO APLIC. AUT. 28.285,71
"""


class BankExtractorPdfFixesTests(unittest.TestCase):
    def test_boleto_recebido_positive_and_wrapped_description_reassembled(self):
        fake_page = MagicMock()
        fake_page.extract_text.return_value = SAMPLE_ITAU_PDF_TEXT
        fake_page.images = []
        fake_page.curves = []
        fake_pdf = MagicMock()
        fake_pdf.__enter__.return_value = fake_pdf
        fake_pdf.__exit__.return_value = None
        fake_pdf.pages = [fake_page]

        with patch("pdfplumber.open", return_value=fake_pdf):
            res = extract_transactions_from_pdf("fake_itau.pdf")

        self.assertEqual(res["bank_name"], "Banco Itaú")
        txs = res["transactions"]
        self.assertEqual(len(txs), 6)

        # 03/11: RENDIMENTOS REND PAGO APLIC AUT MAIS reconstruído (não "Lançamento Bancário") e positivo
        rend = txs[2]
        self.assertEqual(rend["trans_date"], "2026-11-03")
        self.assertEqual(rend["history"], "RENDIMENTOS REND PAGO APLIC AUT MAIS")
        self.assertEqual(rend["amount"], Decimal("0.03"))
        self.assertFalse(rend["internal"])

        # 04/11: BOLETO RECEBIDO 04/11S deve ser POSITIVO (+26.186,98)
        bol = txs[5]
        self.assertEqual(bol["trans_date"], "2026-11-04")
        self.assertEqual(bol["history"], "BOLETO RECEBIDO 04/11S")
        self.assertEqual(bol["amount"], Decimal("26186.98"))

        # Saldo final calculado bate exatamente com o SALDO TOTAL DISPONÍVEL DIA (28.286,71)
        self.assertEqual(res["final_balance"], Decimal("28286.71"))

    def test_scanned_pdf_raises_clear_message(self):
        fake_page = MagicMock()
        fake_page.extract_text.return_value = "   "
        fake_page.images = [{}]
        fake_pdf = MagicMock()
        fake_pdf.__enter__.return_value = fake_pdf
        fake_pdf.__exit__.return_value = None
        fake_pdf.pages = [fake_page]

        with patch("pdfplumber.open", return_value=fake_pdf), patch(
            "app.engine.document_ocr._scan_pdf_page", return_value=[]
        ):
            with self.assertRaises(ValueError) as ctx:
                extract_transactions_from_pdf("scanned.pdf")
        self.assertIn("página 1 ilegível", str(ctx.exception).lower())

    def test_batch_excel_export_and_divergent_items_sheet(self):
        import os, tempfile, openpyxl
        from app.engine.bank_extractor import convert_multiple_bank_statements_to_excel
        from app.engine.elyon_processor import export_elyon_to_excel

        tmp = tempfile.mkdtemp()
        batch_out = os.path.join(tmp, "batch.xlsx")
        sample_parsed = {
            "bank_name": "Banco Itaú",
            "company_name": "EMPRESA TESTE",
            "period": "01/10/2026 a 31/10/2026",
            "final_balance": Decimal("100.00"),
            "transactions": [
                {"trans_date": "2026-10-05", "trans_date_br": "05/10/2026", "history": "PIX", "counterparty": "A", "cnpj_cpf": "", "amount": Decimal("100.00"), "balance": Decimal("100.00"), "internal": False}
            ],
        }
        convert_multiple_bank_statements_to_excel(
            [("Extrato_Outubro.pdf", sample_parsed), ("Extrato_Novembro.pdf", sample_parsed)],
            batch_out,
        )
        wb_b = openpyxl.load_workbook(batch_out)
        self.assertEqual(wb_b.sheetnames, ["Resumo", "Extrato_Outubro", "Extrato_Novembro"])
        wb_b.close()

        # Testa aba Itens Divergentes no Excel do ELYON
        elyon_out = os.path.join(tmp, "elyon_div.xlsx")
        export_elyon_to_excel(
            {
                "conferencia": [{"date": "2026-10-05", "date_br": "05/10/2026", "valor_extrato": -500.0, "valor_relatorio": -300.0, "diferenca": -200.0, "status": "DIVERGENTE"}],
                "relatorio": [{"date": "2026-10-05", "date_br": "05/10/2026", "history": "PGTO FORN A", "amount": -300.0}],
                "extrato_items": [
                    {"date": "2026-10-05", "date_br": "05/10/2026", "history": "BOLETO FORN A", "amount": -300.0},
                    {"date": "2026-10-05", "date_br": "05/10/2026", "history": "TARIFA NAO LANCADA", "amount": -200.0},
                ],
            },
            elyon_out,
        )
        wb_e = openpyxl.load_workbook(elyon_out)
        self.assertEqual(wb_e.sheetnames, ["Conferencia", "Relatório", "Itens Divergentes"])
        ws_div = wb_e["Itens Divergentes"]
        self.assertEqual(ws_div["C2"].value, "TARIFA NAO LANCADA")
        self.assertEqual(ws_div["D2"].value, -200.0)
        wb_e.close()


if __name__ == "__main__":
    unittest.main()
