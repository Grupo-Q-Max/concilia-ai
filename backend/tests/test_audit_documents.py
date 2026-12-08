from copy import deepcopy
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import openpyxl
from fastapi.testclient import TestClient
from pypdf import PdfReader

from app.engine.audit_documents import audit_document


HEADER = ["Código", "Classificação", "Descrição da conta", "Saldo Anterior", "Débito", "Crédito", "Saldo Atual"]
BALANCED = [
    [1, "1", "Ativo", 130, 30, 10, 150],
    [2, "1.1", "Banco", 130, 30, 10, 150],
    [3, "2", "Passivo", -130, 0, 0, -130],
    [4, "2.1", "Obrigações", -60, 0, 0, -60],
    [5, "2.2", "Patrimônio Líquido", -70, 0, 0, -70],
    [6, "3", "Despesas", 0, 10, 0, 10],
    [7, "3.1", "Aluguel", 0, 10, 0, 10],
    [8, "4", "Receitas", 0, 0, 30, -30],
    [9, "4.1", "Prestação de serviços", 0, 0, 30, -30],
]


def write_workbook(path: Path, sheet: str, rows: list[list]) -> None:
    workbook = openpyxl.Workbook()
    workbook.active.title = sheet
    for row in rows:
        workbook.active.append(row)
    workbook.save(path)
    workbook.close()


class AuditDocumentsTest(TestCase):
    def test_homonymous_parent_and_child_are_explained_and_counted_once(self):
        rows = deepcopy(BALANCED)
        rows[0][2] = "Ativo"
        rows[1][2] = "Ativo"
        with TemporaryDirectory() as directory:
            path = Path(directory) / "balancete.xlsx"
            write_workbook(path, "Balancete", [HEADER, *rows])
            report = audit_document(path)["reports"][0]

        self.assertEqual(report["rows"][0]["hierarchy_note"], "Conta sintética com o mesmo nome das subcontas 2.")
        self.assertIn("Conta analítica", report["rows"][1]["hierarchy_note"])
        self.assertFalse(any(f["rule_id"] == "duplicidade" for f in report["audit"]["findings"]))
        totals = {item["label"]: item["value"] for item in report["totals"]}
        self.assertEqual(totals["Ativo"], 150)
        self.assertEqual(totals["Passivo + PL + resultado"], 150)

    def test_dre_totalizers_use_stated_totals_and_sum_only_section_details(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "dre.xlsx"
            write_workbook(path, "D.R.E.", [
                ["Descrição", "Saldo", "Total"],
                ["Custos", None, None],
                ["Matéria-prima", -40, None],
                ["Frete", -10, -50],
                ["Receita líquida", None, 100],
                ["Lucro bruto", None, 50],
                ["Lucro do exercício", None, 50],
            ])
            totals = {item["label"]: item["value"] for item in audit_document(path)["reports"][0]["totals"]}

        self.assertEqual(totals["Custos"], -50)
        self.assertEqual(totals["Resultado do exercício"], 50)

    def test_dre_balance_nature_uses_signed_details_and_skips_totals(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "dre.xlsx"
            write_workbook(path, "D.R.E.", [
                ["Descrição", None, "Saldo", "D/C", "Total"],
                ["Receita bruta", None, -50, None, 150],
                [None, "Venda regular", 150],
                [None, "Receita com saldo devedor", -20],
                [None, "Receita com indicador credor", -12, "C"],
                [None, "Receita com saldo zero", 0],
                ["(-) Deduções da receita"],
                [None, "ISS", -5],
                ["Receita líquida", None, -100],
                ["Custos", None, 15],
                [None, "Custo com saldo credor", 8],
                [None, "Custo com indicador devedor", "12,00D"],
                ["Resultado bruto", None, -110],
                ["Despesas financeiras", None, None, None, -2],
                [None, "Tarifas regulares", "(2,00)"],
                [None, "Despesa com saldo credor", "15,00C"],
                ["Resultado antes do IR", None, -90],
                [None, "Ajuste sem grupo", 5],
            ])
            report = audit_document(path)["reports"][0]

        audit = report["audit"]
        self.assertEqual(audit["severity"], "atencao")
        self.assertEqual(audit["checks"][0]["id"], "natureza")
        findings = audit["findings"]
        self.assertEqual(
            [(row["account"], row["amount"]) for row in findings],
            [("Receita com saldo devedor", -20), ("Custo com saldo credor", 8), ("Despesa com saldo credor", 15)],
        )
        rows = {row["description"]: row for row in report["rows"]}
        self.assertEqual((rows["Venda regular"]["nature"], rows["ISS"]["nature"]), ("C", "D"))
        self.assertEqual(rows["Receita com indicador credor"]["balance"], 12)
        self.assertEqual(rows["Custo com indicador devedor"]["balance"], -12)
        for name in ("Receita bruta", "Receita líquida", "Custos", "Resultado bruto", "Ajuste sem grupo"):
            self.assertIsNone(rows[name]["expected_nature"])

    def test_dre_with_only_totals_cannot_report_nature_as_ok(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "dre.xlsx"
            write_workbook(path, "D.R.E.", [
                ["Descrição", "Saldo", "Total"],
                ["Despesas operacionais", None, 100],
                ["Resultado do exercício", None, -100],
            ])
            report = audit_document(path)["reports"][0]

        self.assertEqual(report["audit"]["checks"][0]["severity"], "atencao")
        self.assertEqual(report["audit"]["findings"], [])

    def test_balanced_trial_balance_includes_open_result_once(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "balancete.xlsx"
            chart = Path(directory) / "plano.xlsx"
            write_workbook(path, "Balancete", [HEADER, *BALANCED])
            write_workbook(chart, "Plano", [HEADER[:2], *(row[:2] for row in BALANCED)])

            report = audit_document(path, chart)["reports"][0]

        self.assertEqual(report["audit"]["severity"], "ok")
        self.assertEqual(report["audit"]["findings"], [])
        checks = {item["id"]: item for item in report["audit"]["checks"]}
        self.assertIn("Passivo R$ 60,00 · PL R$ 70,00 · Resultado em aberto R$ 20,00", checks["equacao"]["detail"])
        self.assertEqual(checks["partidas"]["detail"], "Débitos R$ 40,00 · Créditos R$ 40,00")

    def test_balance_sheet_uses_explicit_nature_for_the_equation(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "balanco.xlsx"
            write_workbook(path, "Balanço patrimonial", [
                ["Classificação", "Descrição da conta", "Saldo"],
                ["1", "Ativo", "150,00D"],
                ["2", "Passivo", "130,00C"],
                ["3", "Patrimônio Líquido", "20,00C"],
            ])
            report = audit_document(path)["reports"][0]

        self.assertEqual(report["kind"], "balanco")
        checks = {item["id"]: item for item in report["audit"]["checks"]}
        self.assertEqual(checks["equacao"]["severity"], "ok")
        self.assertEqual(checks["partidas"]["severity"], "atencao")
        self.assertEqual([row["nature"] for row in report["rows"]], ["D", "C", "C"])

    def test_flags_balance_nature_only_for_analytical_accounts(self):
        rows = [
            [10, "1", "Ativo", -46, 0, 0, -46],
            [11, "1.2", "Ativo não circulante", -25, 0, 0, -25],
            [12, "1.2.3", "Investimentos", -25, 0, 0, -25],
            [13, "1.2.3.02", "Equivalência patrimonial", -25, 0, 0, -25],
            [14, "1.2.3.02.000002", "(-) Investida A", -15, 0, 0, -15],
            [15, "1.2.3.02.000003", "Investida B", -10, 0, 0, -10],
            [16, "1.3", "Grupo com nível intermediário omitido", None, 0, 0, None],
            [17, "1.3.01.000001", "Investida C", -8, 0, 0, -8],
            [18, "1.4", "Grupo com subconta apenas no plano", -6, 0, 0, -6],
            [19, "1.20", "Conta de nível curto", -6, 0, 0, -6],
        ]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "balancete.xlsx"
            chart = Path(directory) / "plano.xlsx"
            write_workbook(path, "Balancete", [HEADER, *rows])
            write_workbook(chart, "Plano", [HEADER[:2], *(row[:2] for row in rows), [20, "1.4.01"], [21, "1.200.01"]])
            report = audit_document(path, chart)["reports"][0]

        findings = report["audit"]["findings"]
        self.assertEqual(
            [finding["account"].split(" · ")[0] for finding in findings if finding["rule_id"] == "natureza"],
            ["14", "15", "17", "19"],
        )
        self.assertTrue(any("possível conta redutora" in f["detail"] for f in findings if f["rule_id"] == "natureza"))
        self.assertTrue(any(f["rule_id"] == "niveis" for f in findings))
        by_code = {row["code"]: row for row in report["rows"]}
        for code in ("10", "11", "12", "13", "16", "18"):
            self.assertEqual(by_code[code]["status"], "sintetica")
            self.assertIsNone(by_code[code]["expected_nature"])

    def test_financial_mismatches_are_critical(self):
        rows = deepcopy(BALANCED)
        rows[0][-1] = 151
        rows[1][4] = 35
        rows[1][-1] = 153
        with TemporaryDirectory() as directory:
            path = Path(directory) / "balancete.xlsx"
            write_workbook(path, "Balancete", [HEADER, *rows])
            audit = audit_document(path)["reports"][0]["audit"]

        self.assertEqual(audit["severity"], "critico")
        critical_rules = {finding["rule_id"] for finding in audit["findings"] if finding["severity"] == "critico"}
        self.assertEqual(critical_rules, {"partidas", "niveis", "evolucao", "equacao"})

    def test_flags_duplicate_wrong_group_unclassified_and_unknown_reference_codes(self):
        rows = [*BALANCED,
                [2, "1.2", "Banco duplicado", 0, 0, 0, 0],
                [22, "1.3", "Banco", 0, 0, 0, 0],
                [23, "1.4", "Despesas com transporte", 0, 0, 10, -10],
                [24, "", "Conta sem classificação", 0, 0, 0, 0],
                [25, "1.5.1", "Conta sem pai", 0, 0, 0, 0]]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "balancete.xlsx"
            chart = Path(directory) / "plano.xlsx"
            write_workbook(path, "Balancete", [HEADER, *rows])
            write_workbook(chart, "Plano", [HEADER[:2], *(row[:2] for row in BALANCED), [23, "3.2"]])
            audit = audit_document(path, chart)["reports"][0]["audit"]

        findings = {item["detail"] for item in audit["findings"]}
        self.assertIn("O código 2 aparece 2 vezes.", findings)
        self.assertIn("Mesmo nome cadastrado também no(s) código(s) 22.", findings)
        self.assertIn("A descrição indica Despesas dentro do grupo Ativo.", findings)
        self.assertIn("Saldo credor em grupo de saldo devedor.", findings)
        self.assertIn("Conta sem classificação contábil válida.", findings)
        self.assertIn("A classificação pai 1.5 não consta no documento.", findings)
        self.assertIn("O código 25 não consta no plano de contas de referência.", findings)
        self.assertIn("O plano associa o código à classificação 3.2.", findings)

    def test_upload_and_pdf_export(self):
        from app.main import app

        client = TestClient(app)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "balancete.xlsx"
            rows = deepcopy(BALANCED)
            rows[0][-1] = 151
            write_workbook(path, "Balancete", [HEADER, *rows])
            files = {"file": (path.name, path.read_bytes())}
            self.assertEqual(client.post("/api/audit/documents", files=files).status_code, 401)
            with patch("app.auth.get_current_user", return_value={"id": "test"}):
                headers = {"Authorization": "Bearer synthetic"}
                response = client.post("/api/audit/documents", files=files, headers=headers)
                self.assertEqual(response.status_code, 200)
                report = response.json()["reports"][0]
                pdf = client.post("/api/audit/report-pdf", headers=headers, json={
                    "filename": path.name, "title": report["title"],
                    "checks": report["audit"]["checks"], "findings": report["audit"]["findings"],
                })
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf.headers["content-type"], "application/pdf")
        text = " ".join(page.extract_text() for page in PdfReader(BytesIO(pdf.content)).pages)
        self.assertIn("Relatório de auditoria contábil", text)
        self.assertIn("Sugestão:", text)
        self.assertIn("Equação patrimonial", text)
