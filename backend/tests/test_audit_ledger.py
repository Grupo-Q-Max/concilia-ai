from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from openpyxl import Workbook
from reportlab.pdfgen import canvas

from app.engine.audit_documents import audit_document


_HEADERS = ["Data", "Lote", "Histórico", "Cta.C.Part.", "Débito", "Crédito", "Saldo", "Saldo-Exercício", "Origem"]


def _write_ledger(path: Path, sections: list[tuple], period=True) -> None:
    workbook = Workbook()
    sheet = workbook.active
    if period:
        sheet.append(["Período:", "01/11/2026 - 30/11/2026"])
    sheet.append(_HEADERS)
    for code, classification, name, opening, rows in sections:
        sheet.append(["Conta:", code, classification, name])
        sheet.append([None, None, "SALDO ANTERIOR", None, None, None, None, opening])
        for row in rows:
            sheet.append(row)
        sheet.append(["Total da conta:"])
    workbook.save(path)
    workbook.close()


class AuditLedgerTest(TestCase):
    def test_composite_lot_period_nature_and_origin(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "razao.xlsx"
            _write_ledger(path, [
                (10, "1.1", "Banco", 150, [
                    ["03/11/2026", 1, "Pagamento", None, None, 100, None, 50, "Automático"],
                    ["01/12/2026", 2, "Pagamento", 20, None, 75, None, -25, "Manual"],
                ]),
                (20, "3.1", "Despesas", 0, [
                    ["03/11/2026", 1, "Pagamento", None, 60, None, None, 60, "Automático"],
                    ["01/12/2026", 2, "Pagamento", 10, 75, None, None, 135, "Importado"],
                ]),
                (30, "3.2", "Custos", 0, [["03/11/2026", 1, "Pagamento", None, 40, None, None, 40, "Sistema"]]),
            ])
            report = audit_document(path)["reports"][0]

        self.assertEqual(report["kind"], "razao")
        self.assertEqual(report["audit"]["severity"], "critico")
        checks = {check["id"]: check["severity"] for check in report["audit"]["checks"]}
        self.assertEqual(checks["razao_contrapartida"], "ok")
        findings = report["audit"]["findings"]
        self.assertEqual(len([f for f in findings if f["rule_id"] == "razao_periodo"]), 2)
        nature = [f for f in findings if f["rule_id"] == "razao_natureza"]
        self.assertEqual(len(nature), 1)
        self.assertIn("Lote 2", nature[0]["source"])
        self.assertEqual(len([f for f in findings if f["rule_id"] == "razao_manual"]), 1)

    def test_checks_lots_by_date_and_does_not_reuse_counterpart_value(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "razao.xlsx"
            _write_ledger(path, [
                (10, "1.1", "Banco A", 0, [
                    ["01/11/2026", 1, "Movimento", 30, 70, None, None, 70],
                    ["01/11/2026", 2, "Movimento", 30, 10, None, None, 80],
                ]),
                (20, "1.2", "Banco B", 0, [["01/11/2026", 1, "Movimento", 30, 70, None, None, 70]]),
                (30, "2.1", "Fornecedor A", 0, [
                    ["01/11/2026", 1, "Movimento", None, None, 100, None, -100],
                    ["02/11/2026", 2, "Movimento", 10, None, 10, None, -110],
                ]),
                (40, "2.2", "Fornecedor B", 0, [["01/11/2026", 1, "Movimento", None, None, 40, None, -40]]),
            ])
            audit = audit_document(path)["reports"][0]["audit"]

        counterpart = [f for f in audit["findings"] if f["rule_id"] == "razao_contrapartida"]
        self.assertEqual([f["amount"] for f in counterpart], [Decimal(40), Decimal(10), Decimal(-10)])
        self.assertTrue(all(f["severity"] == "critico" for f in counterpart))

    def test_pdf_reads_posting_side_and_history_wrapped_to_next_line(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "razao.pdf"
            pdf = canvas.Canvas(str(path))
            pdf.setFont("Helvetica", 8)
            pdf.drawString(10, 800, "Período: 01/11/2026 - 30/11/2026")
            for x, text in [(10, "Data"), (58, "Lote"), (83, "Histórico"), (258, "Cta.C.Part."),
                            (329, "Débito"), (383, "Crédito"), (460, "Saldo"), (495, "Saldo-Exercício")]:
                pdf.drawString(x, 765, text)
            for y, code, classification, name, counterpart, movement_x, accumulated in (
                (740, "10", "1.1", "Banco", "20", 353, "45,00D"),
                (660, "20", "2.1", "Fornecedor", "10", 409, "45,00C"),
            ):
                pdf.drawString(10, y, f"Conta: {code} - {classification} {name}")
                pdf.drawString(10, y - 15, "03/11/2026")
                pdf.drawRightString(76, y - 15, "5")
                pdf.drawString(83, y - 15, "Lançamento manual")
                pdf.drawRightString(298, y - 15, counterpart)
                pdf.drawRightString(movement_x, y - 15, "45,00")
                pdf.drawRightString(553, y - 15, accumulated)
                pdf.drawString(83, y - 27, "Histórico complementar")
                pdf.drawString(10, y - 45, "Total da conta:")
            pdf.save()
            report = audit_document(path)["reports"][0]

        self.assertEqual([(row["debit"], row["credit"]) for row in report["rows"]], [(45, 0), (0, 45)])
        self.assertTrue(all(row["description"].endswith("Histórico complementar") for row in report["rows"]))
        self.assertTrue(all(row["origin"] == "manual" for row in report["rows"]))
        self.assertEqual({f["rule_id"] for f in report["audit"]["findings"]}, {"razao_manual"})
