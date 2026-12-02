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


if __name__ == "__main__":
    unittest.main()
