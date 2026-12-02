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

    def test_banco_do_brasil_inf_column_and_bb_rende_facil(self):
        rows = [
            ["Extrato Conta Corrente"],
            ["Agencia", "29491", "Conta corrente", "000000188530"],
            ["Data", "observacao", "Data balancete", "Agencia Origem", "Lote", "Numero Documento", "Cod. Historico", "Historico", "Valor R$ ", "Inf."],
            ["30/09/2026", " ", "30/09/2026", "0000", "00000", "000", "000", "Saldo Anterior           ", 0, "C"],
            ["01/10/2026", " ", "01/10/2026", "0000", "14397", "001", "821", "Pix - Recebido           ", 1250.0, "C"],
            ["01/10/2026", " ", "01/10/2026", "2949", "99015", "002", "470", "Transferência enviada    ", 588.93, "D"],
            ["01/10/2026", " ", "01/10/2026", "0000", "00000", "003", "351", "BB Rende Fácil           ", 661.07, "D"],
            ["31/10/2026", " ", "31/10/2026", "0000", "00000", "000", "999", "S A L D O                ", 0, "C"],
        ]
        entries = _extract_extrato_rows(rows)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["amount"], 1250.0)
        self.assertEqual(entries[1]["amount"], -588.93)

    def test_bradesco_stops_at_ultimos_lancamentos(self):
        rows = [
            ["", "Bradesco Net Empresa"],
            ["Data", "Lançamento", "Dcto.", "Crédito (R$)", "Débito (R$)", "Saldo (R$)"],
            ["30/09/2026", "SALDO ANTERIOR", "", "", "", "3.018,58"],
            ["14/10/2026", "PIX RECEBIDO", "1", "15.000,00", "", "18.018,58"],
            ["14/10/2026", "TRANSF CC", "2", "", "-2.500,00", "15.518,58"],
            ["Total", "", "", "15.000,00", "-2.500,00", "15.518,58"],
            ["Últimos Lançamentos", "", "", "", "", ""],
            ["Data", "Lançamento", "Dcto.", "Crédito (R$)", "Débito (R$)", "Saldo (R$)"],
            ["05/11/2026", "LANCAMENTO NOVEMBRO", "3", "2.800,00", "", "18.318,58"],
        ]
        entries = _extract_extrato_rows(rows)
        self.assertEqual(len(entries), 2)
        self.assertEqual(round(sum(e["amount"] for e in entries), 2), 12500.0)


if __name__ == "__main__":
    unittest.main()
