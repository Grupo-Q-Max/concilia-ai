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


if __name__ == "__main__":
    unittest.main()
