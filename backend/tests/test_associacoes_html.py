import os
import tempfile
import unittest

from app.engine.associacoes_processor import process_associacoes_files


HTML_XLS = (
    "<table border='1'><tr><th>Documento</th><th>Data</th><th>Valor Cr\xe9dito</th><th>Valor D\xe9bito</th></tr>"
    "<tr class='td2'><td colspan='3'><strong>Saldo (30/09/2026): </strong></td><td align='right'>1.000,00</td></tr>"
    "<tr><td>Servi\xe7os - NF:6995 - Insight</td><td>05/10/2026</td><td>&nbsp;</td><td>4.355,44</td></tr>"
    "<tr><td>Lancamento Diverso - Mercado Energia</td><td>08/10/2026</td><td>483,00</td><td>&nbsp;</td></tr>"
    "<tr><td>IOF e IR - Banco Ita\xfa</td><td>31/10/2026</td><td>-31,63</td><td>&nbsp;</td></tr>"
    "<tr class='td2'><td colspan='2'><strong>Total: </strong></td><td>451,37</td><td>4.355,44</td></tr>"
    "</table>"
)


class AssociacoesHtmlXlsTests(unittest.TestCase):
    def test_html_disguised_as_xls_cp1252(self):
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "RelExtrato2.xls")
        with open(path, "wb") as f:
            f.write(HTML_XLS.encode("cp1252"))

        res = process_associacoes_files([(path, "RelExtrato2.xls")])
        rows = res["transformado"]
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["amount"], -4355.44)
        self.assertTrue(rows[0]["history"].startswith("PAGAMENTO Servi\u00e7os"))
        self.assertEqual(rows[1]["amount"], 483.0)
        self.assertTrue(rows[1]["history"].startswith("RECEBIMENTO "))
        # Valor negativo na coluna de entrada (IOF/IR) deve reduzir o saldo, não somar
        self.assertEqual(rows[2]["amount"], -31.63)
        self.assertTrue(rows[2]["history"].startswith("PAGAMENTO "))
        self.assertAlmostEqual(res["summary"]["total_liquido"], 451.37 - 4355.44, places=2)

    def test_associacoes_conferencia_with_extrato_and_excel_export(self):
        import openpyxl
        from app.engine.associacoes_processor import export_associacoes_to_excel

        tmp = tempfile.mkdtemp()
        rel_path = os.path.join(tmp, "RelExtrato2.xls")
        with open(rel_path, "wb") as f:
            f.write(HTML_XLS.encode("cp1252"))

        ext_path = os.path.join(tmp, "extrato_banco.csv")
        with open(ext_path, "w", encoding="utf-8") as f:
            f.write("Data;Lançamento;Valor (R$)\n")
            f.write("05/10/2026;BOLETO PAGO INSIGHT;-4.355,44\n")
            f.write("08/10/2026;PIX RECEBIDO MERCADO ENERGIA;483,00\n")
            f.write("31/10/2026;IOF E IR;-31,63\n")

        res = process_associacoes_files([(rel_path, "RelExtrato2.xls")], extrato_path=ext_path)
        self.assertTrue(res["has_extrato"])
        self.assertEqual(res["summary"]["count_extrato"], 3)
        self.assertEqual(res["summary"]["days_total"], 3)
        self.assertEqual(res["summary"]["days_ok"], 3)
        self.assertEqual(res["summary"]["days_divergent"], 0)
        self.assertAlmostEqual(res["summary"]["total_diferenca"], 0.0, places=2)

        out_xlsx = os.path.join(tmp, "out.xlsx")
        export_associacoes_to_excel(res, out_xlsx)
        wb = openpyxl.load_workbook(out_xlsx)
        self.assertEqual(wb.sheetnames, ["Conferencia", "Transformado", "Consolidado"])
        wb.close()


if __name__ == "__main__":
    unittest.main()
