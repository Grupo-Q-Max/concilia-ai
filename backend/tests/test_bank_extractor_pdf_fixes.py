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
        fake_pdf = MagicMock()
        fake_pdf.__enter__.return_value = fake_pdf
        fake_pdf.__exit__.return_value = None
        fake_pdf.pages = [fake_page]

        with patch("pdfplumber.open", return_value=fake_pdf), patch(
            "app.engine.bank_extractor._ocr_pdf_to_lines", return_value=[]
        ):
            with self.assertRaises(ValueError) as ctx:
                extract_transactions_from_pdf("scanned.pdf")
        self.assertIn("imagem escaneada", str(ctx.exception).lower())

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
                "conferencia": [{"date": "2026-10-05", "date_br": "05/10/2026", "valor_extrato": -550.0, "valor_relatorio": -300.0, "diferenca": -250.0, "status": "DIVERGENTE"}],
                "relatorio": [{"date": "2026-10-05", "date_br": "05/10/2026", "history": "PGTO FORN A", "amount": -300.0}],
                "extrato_items": [
                    {"date": "2026-10-05", "date_br": "05/10/2026", "history": "BOLETO FORN A", "amount": -300.0},
                    {"date": "2026-10-05", "date_br": "05/10/2026", "history": "TARIFA NAO LANCADA", "amount": -200.0},
                    {"date": "2026-10-05", "date_br": "05/10/2026", "history": "PIX FORN B", "amount": -50.0},
                ],
            },
            elyon_out,
        )
        wb_e = openpyxl.load_workbook(elyon_out)
        self.assertEqual(wb_e.sheetnames, ["Conferencia", "Relatório", "Itens Divergentes", "Tarifas e Rendimentos"])
        self.assertEqual(
            list(wb_e["Itens Divergentes"].iter_rows(min_row=2, min_col=3, max_col=4, values_only=True)),
            [("PIX FORN B", -50.0), ("Lançamentos sem par no mesmo dia", "=SUM(D2:D2)")],
        )
        self.assertEqual(
            list(wb_e["Tarifas e Rendimentos"].iter_rows(min_row=2, min_col=3, max_col=4, values_only=True)),
            [("TARIFA NAO LANCADA", -200.0), ("Lançamentos bancários prontos para contabilização", "=SUM(D2:D2)")],
        )
        wb_e.close()

    def test_stone_reverse_chronological_statement_balances_and_wrapped_rows(self):
        lines = [
            "Extrato de Conta Corrente stone",
            "Emitido em 3 de dezembro de 2026 às 16:52:28",
            "Período: 01/01/26 a 03/12/26",
            "DATA TIPO DESCRIÇÃO VALOR SALDO CONTRAPARTE",
            "04/01/26 Saída AYNOA PIRES PENA LANDIM -R$ 50,00 R$ 4.007,95",
            "04/01/26 Saída Sim -R$ 57,00 R$ 4.057,95",
            "04/01/26 Saída Diana Da Silva Fernandes -R$ 50,00 R$ 4.114,95",
            "04/01/26 Saída RAFAEL LEITE DOS SANTOS -R$ 35,00 R$ 4.164,95",
            "04/01/26 Saída LUCIANO JOSE DA SILVA -R$ 250,00 R$ 4.199,95",
            "04/01/26 Saída JONAS HENRIQUE DA SILVA -R$ 10,00 R$ 4.449,95",
            "03/01/26 Saída PADARIA ASTRO REI -R$ 124,79 R$ 4.459,95",
            "03/01/26 Saída Josenascimentodos -R$ 24,08 R$ 4.584,74",
            "03/01/26 Saída Dinheiro Guardado Reserva Stone -R$ 540,00 R$ 4.608,82",
            "03/01/26 Saída Dinheiro Guardado Reserva Stone -R$ 270,00 R$ 5.148,82",
            "03/01/26 Entrada Diana da Silva Fernandes R$ 5.400,00 R$ 5.418,82",
            "03/01/26 Saída Cicera De Souza -R$ 150,00 R$ 18,82",
            "02/01/26 Saída GETNINJAS LTDA -R$ 179,00 R$ 168,82",
            "02/01/26 Saída LENIRA ANTUNES -R$ 26,66 R$ 347,82",
            "ROTA 64",
            "01/01/26 Saída R$ 68,49 R$ 374,48",  # simulates OCR dropping thin orange '-'
            "Débito | Físico",
            "01/01/26 Saída DL*GOOGLE YouTub -R$ 21,90 R$ 442,97",
            "01/01/26 Saída ECOILHA -R$ 40,00 R$ 464,87",
            "01/01/26 Saída ONTIME ECOILHA -R$ 34,50 R$ 504,87",
            "01/01/26 Saída SUPERMERCADOS MINIMAXX -R$ 256,81 R$ 539,37",
        ]
        fake_page = MagicMock()
        fake_page.extract_text.return_value = "\n".join(lines)
        fake_pdf = MagicMock()
        fake_pdf.__enter__.return_value = fake_pdf
        fake_pdf.__exit__.return_value = None
        fake_pdf.pages = [fake_page]

        with patch("pdfplumber.open", return_value=fake_pdf):
            res = extract_transactions_from_pdf("fake_stone.pdf")
        self.assertEqual(res["bank_name"], "Stone")
        self.assertEqual(res["period"], "01/01/26 a 03/12/26")
        self.assertEqual(res["initial_balance"], Decimal("796.18"))
        self.assertEqual(res["final_balance"], Decimal("4007.95"))
        self.assertEqual(res["reported_final_balance"], Decimal("4007.95"))
        self.assertEqual(len(res["transactions"]), 19)
        # Chronological order: oldest (01/01/2026) first, newest (04/01/2026) last
        self.assertEqual(res["transactions"][0]["trans_date"], "2026-01-01")
        self.assertEqual(res["transactions"][0]["amount"], Decimal("-256.81"))
        self.assertEqual(res["transactions"][0]["balance"], Decimal("539.37"))
        self.assertEqual(res["transactions"][-1]["trans_date"], "2026-01-04")
        self.assertEqual(res["transactions"][-1]["balance"], Decimal("4007.95"))
        # Wrapped ROTA 64 row preserved counterparty and inferred outflow from "Saída"
        rota = next(t for t in res["transactions"] if "ROTA 64" in t["history"])
        self.assertEqual(rota["amount"], Decimal("-68.49"))
        self.assertEqual(rota["balance"], Decimal("374.48"))
        # Exact daily closing balances
        self.assertEqual(
            res["reported_daily_balances"],
            {
                "2026-01-01": Decimal("374.48"),
                "2026-01-02": Decimal("168.82"),
                "2026-01-03": Decimal("4459.95"),
                "2026-01-04": Decimal("4007.95"),
            },
        )


if __name__ == "__main__":
    unittest.main()
