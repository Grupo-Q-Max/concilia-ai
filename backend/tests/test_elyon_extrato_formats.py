import unittest

from app.engine.elyon_processor import _extract_extrato_rows


class ElyonExtratoFormatsTests(unittest.TestCase):
    def test_itau_excel_with_header_offset_and_saldo_column(self):
        # Extrato Itaú real: cabeçalho na linha 6, Col A=Data, Col B=Lançamento, Col D=Valor (R$), Col E=Saldo (R$)
        rows = [
            ["Itaú Empresas", None, None, None, None],
            ["Agência: 1234  Conta: 56789-0", None, None, None, None],
            [None, None, None, None, None],
            ["Data", "Lançamento", "Ag./Origem", "Valor (R$)", "Saldo (R$)"],
            ["01/10/2026", "SALDO ANTERIOR", "", "", "50.000,00"],
            ["05/10/2026", "PIX RECEBIDO CLIENTE A", "0001", "1.200,50", "51.200,50"],
            ["05/10/2026", "PAGAMENTO BOLETO FORN B", "0001", "-450,00", "50.750,50"],
            ["05/10/2026", "SALDO TOTAL DISPONÍVEL DIA", "", "", "50.750,50"],
            ["05/10/2026", "APLIC AUT MAIS", "", "-500,00", "50.750,50"],
        ]
        entries = _extract_extrato_rows(rows)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["date"], "2026-10-05")
        self.assertEqual(entries[0]["amount"], 1200.50)
        self.assertEqual(entries[1]["amount"], -450.00)

    def test_credit_debit_separate_columns(self):
        rows = [
            ["Extrato Conta Corrente"],
            ["Data", "Histórico", "Crédito (R$)", "Débito (R$)", "Saldo"],
            ["10/10/2026", "TED RECEBIDA", "3.000,00", "", "13.000,00"],
            ["10/10/2026", "TARIFA BANCARIA", "", "45,90", "12.954,10"],
            ["10/10/2026", "TOTAL", "3.000,00", "45,90", "12.954,10"],
        ]
        entries = _extract_extrato_rows(rows)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["amount"], 3000.00)
        self.assertEqual(entries[1]["amount"], -45.90)

    def test_trailing_dc_indicator(self):
        rows = [
            ["Data", "Descrição", "Valor"],
            ["15/10/2026", "PAGAMENTO FORNECEDOR", "800,00 D"],
            ["15/10/2026", "DEPOSITO CLIENTE", "1.500,00 C"],
        ]
        entries = _extract_extrato_rows(rows)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["amount"], -800.00)
        self.assertEqual(entries[1]["amount"], 1500.00)


if __name__ == "__main__":
    unittest.main()
