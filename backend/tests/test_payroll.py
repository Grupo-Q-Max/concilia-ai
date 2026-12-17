from io import BytesIO
from unittest import TestCase

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from app.main import app
from tests.support import auth_headers, create_test_user


def workbook(rows):
    book = Workbook()
    for row in rows:
        book.active.append(row)
    output = BytesIO()
    book.save(output)
    return output.getvalue()


def provision_workbook(principal, items, total=30):
    header = ["Código", "Nome do empregado", None, principal, "Encargos", None, None, None, None, "Total"]
    charges = [None] * 4 + ["INSS Empresa", "INSS RAT", "INSS Terc.", "FGTS", "PIS"]
    rows = [header, charges]
    for code, name, amount in ((1, "Funcionária Á", 10), (2, "Funcionário B", 20)):
        rows.append([code, name])
        rows.extend([[None, None, item, amount, 0, 0, 0, 0, 0, amount] for item in items])
    rows.append(["Total Geral:"])
    rows.extend([[None, None, item, total, 0, 0, 0, 0, 0, total] for item in items])
    return workbook(rows)


def employer_charges_workbook():
    return workbook([
        ["Código", "Nome do empregado", None, "Remuneração", "FGTS", "FGTS Rescisório",
         "INSS Emp.", "INSS Terc.", "RAT", "Deduções", "PIS", "Total"],
        ["EMPREGADOS"],
        [1, "Funcionária Á", "Total:", 100, 8, 0, 20, 0, 2, 0, 0, 30],
        ["CONTRIBUINTES"],
        [2, "Funcionário B", "Total:", 200, 0, 0, 40, 0, 0, 0, 0, 40],
        [None, None, "Total:", 300, 8, 0, 60, 0, 2, 0, 0, 70],
    ])


class TestPayroll(TestCase):
    def test_pending_sheet_and_registry_reuse_by_company_user_and_month(self):
        movements = workbook([
            ["Matrícula", "Nome", "Valor calculado", "Tipo"],
            ["12 - Evento padrão"],
            [2, "Funcionário B", "40,00", "P"],
        ])
        files = {"movements": ("movimentos.xlsx", movements)}
        client = self.enterContext(TestClient(app))
        headers = auth_headers(create_test_user())
        scope = {"cnpj": "10.001.000/0001-00", "competence": "2026-10"}

        def preview(fields, *, auth=headers, extra_files=None):
            result = client.post("/api/payroll/preview", files={**files, **(extra_files or {})}, headers=auth, data=fields)
            self.assertEqual(result.status_code, 200, result.text)
            return result.json()

        pending, = preview(scope)["pending"]
        row = {"key": "fixture-key", "name": pending["name"], "registration": pending["registration"]}
        response = client.post("/api/payroll/departments/sheet", headers=headers, json=[row])
        self.assertEqual(response.status_code, 200, response.text)
        book = load_workbook(BytesIO(response.content))
        sheet = book["Departamentos pendentes"]
        self.assertEqual(sheet["C2"].value, "2")
        sheet["D2"] = "Atendimento"
        with BytesIO() as output:
            book.save(output)
            imported = client.post("/api/payroll/departments/sheet/import", headers=headers, files={"sheet": ("revisao.xlsx", output.getvalue())})
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(imported.json(), {"assignments": {"fixture-key": "Atendimento"}})
        sheet["D2"] = "=1+1"
        with BytesIO() as output:
            book.save(output)
            rejected = client.post("/api/payroll/departments/sheet/import", headers=headers, files={"sheet": ("revisao.xlsx", output.getvalue())})
        book.close()
        self.assertEqual(rejected.status_code, 422)

        confirmation = client.post("/api/payroll/departments/confirm", headers=headers, json={
            **scope, "rows": [{**row, "department": "Atendimento"}],
        })
        self.assertEqual(confirmation.status_code, 200, confirmation.text)
        self.assertEqual(confirmation.json(), {"saved": 1})
        november = {**scope, "competence": "2026-11"}
        self.assertEqual(preview(november)["summary"][0]["department"], "Atendimento")
        self.assertTrue(preview({**november, "reuse_departments": "false"})["pending"])
        self.assertTrue(preview({**scope, "competence": "2026-09"})["pending"])
        self.assertTrue(preview({**november, "cnpj": "10.001.000/0002-00"})["pending"])
        self.assertTrue(preview(november, auth=auth_headers(create_test_user()))["pending"])
        roster = ("setores.xlsx", workbook([["Matrícula", "DPTO"], [2, "Operações"]]))
        self.assertEqual(preview(november, extra_files={"roster": roster})["summary"][0]["department"], "Operações")
        other_name = workbook([["Matrícula", "Nome", "Valor calculado", "Tipo"], ["12 - Evento padrão"], [2, "Novo funcionário", "40,00", "P"]])
        self.assertTrue(preview(november, extra_files={"movements": ("movimentos.xlsx", other_name)})["pending"])

    def test_preview_dpto_review_and_excel(self):
        movements = workbook([
            ["Código", None, "Nome", None, "Valor calculado", None, "Tipo", None, "Unidade"],
            ["3 - Horas férias"],
            [1, None, "Funcionária Á", None, None, "0,10", None, "P", "Horas"],
            [2, None, "Funcionário B", None, None, "0,20", None, "P", "Horas"],
            [None, None, "Total da rubrica", None, None, "0,30"],
            ["Código", None, "Nome", None, "Valor calculado", None, "Tipo", None, "Unidade"],
            ["4 - Desconto de exemplo"],
            [1, None, "Funcionária Á", None, None, "0,05", None, "D", "Valor"],
            ["5 - Base informativa"],
            [1, None, "Funcionária Á", None, None, "1,00", None, "I", "Valor"],
        ])
        roster = workbook([
            ["DPTO", "EMPREGADO"], ["Operações", "FUNCIONARIA A"],
        ])
        files = {"movements": ("movimentos.xlsx", movements), "roster": ("setores.xlsx", roster)}
        client = TestClient(app)
        self.assertEqual(client.post("/api/payroll/preview", files=files).status_code, 401)
        headers = auth_headers(create_test_user())
        response = client.post("/api/payroll/preview", files=files, headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        review = response.json()
        self.assertEqual(review["movement_count"], 4)
        self.assertEqual([row["registration"] for row in review["pending"]], ["2"])
        self.assertEqual(review["summary"], [])
        csv_roster = ("setores.csv", "DPTO;EMPREGADO\nOperações;FUNCIONARIA A\n".encode())
        csv_preview = client.post("/api/payroll/preview", files={**files, "roster": csv_roster}, headers=headers)
        self.assertEqual(csv_preview.status_code, 200, csv_preview.text)
        self.assertEqual(csv_preview.json(), review)
        self.assertEqual(client.post("/api/payroll/export", files=files, headers=headers).status_code, 409)

        import json

        form = {"assignments": json.dumps({review["pending"][0]["id"]: "Operações"})}
        response = client.post("/api/payroll/preview", files=files, headers=headers, data=form)
        self.assertEqual(response.status_code, 200, response.text)
        report = response.json()
        self.assertEqual(report["pending"], [])
        earnings = next(row for row in report["summary"] if row["kind"] == "Provento")
        self.assertEqual(earnings["amount"], "0.30")
        self.assertEqual(report["totals"], {"earnings": "0.30", "deductions": "0.05", "informational": "1.00", "net": "0.25"})
        form["accounts"] = json.dumps({earnings["id"]: {"debit": "001.02", "credit": "002.03"}})
        response = client.post("/api/payroll/export", files=files, headers=headers, data=form)
        self.assertEqual(response.status_code, 200)
        with BytesIO(response.content) as file:
            exported = load_workbook(file, read_only=True)
            rows = list(exported["Resumo lançamentos"].values)
            line = next(row for row in rows if row[0] == "Provento")
            self.assertEqual(line[:6], ("Provento", "3 - Horas férias", "Operações", 0.3, "001.02", "002.03"))
            self.assertIn("Informativos", exported.sheetnames)
            exported.close()

        vacation = (
            "Valor transferido", "Saldo prov. anterior", "Provisão do mês", "Diferença no mês", "Provisionado no mês",
            "Gozadas no mês", "Indenizadas no mês", "Estorno de férias", "Valor a transferir", "Saldo atual",
        )
        thirteenth = (
            "Valor transferido", "Saldo prov. anterior", "Provisão do mês", "Ajuste no mês", "Provisionado no mês",
            "13º pago no mês", "13º adiant. no mês", "Estorno de 13º", "Valor a transferir", "Saldo atual",
        )
        for report_type, source, principal, total in (
            ("vacation", provision_workbook("Férias", vacation), "Férias", "30.00"),
            ("thirteenth", provision_workbook("13º Salário", thirteenth), "13º Salário", "30.00"),
            ("employer_charges", employer_charges_workbook(), "Remuneração", "300.00"),
        ):
            with self.subTest(report_type=report_type):
                report_files = {**files, "movements": ("relatorio.xlsx", source)}
                fields = {"report_type": report_type}
                preview = client.post("/api/payroll/preview", headers=headers, files=report_files, data=fields)
                self.assertEqual(preview.status_code, 200, preview.text)
                review = preview.json()
                self.assertEqual(review["columns"][0], principal)
                self.assertEqual(review["department_rows"], [])
                self.assertEqual(review["total_rows"][0]["amounts"][0], total)
                self.assertEqual(len(review["pending"]), 1)
                self.assertEqual(client.post("/api/payroll/export", headers=headers, files=report_files, data=fields).status_code, 409)

                fields["assignments"] = json.dumps({review["pending"][0]["id"]: "Administrativo"})
                preview = client.post("/api/payroll/preview", headers=headers, files=report_files, data=fields)
                self.assertEqual(preview.status_code, 200, preview.text)
                summary = preview.json()
                self.assertEqual(summary["pending"], [])
                self.assertEqual([dept["department"] for dept in summary["department_rows"]], ["Administrativo", "Operações"])
                response = client.post("/api/payroll/export", headers=headers, files=report_files, data=fields)
                self.assertEqual(response.status_code, 200)
                with BytesIO(response.content) as file:
                    exported = load_workbook(file, read_only=True)
                    try:
                        rows = list(exported["Total geral"].values)
                        data = next(row for row in rows if row[0] == "Total geral")
                        self.assertEqual(data[2 if summary["has_items"] else 1], float(total))
                    finally:
                        exported.close()

        inconsistent = {**files, "movements": ("ferias.xlsx", provision_workbook("Férias", vacation, total=31))}
        error = client.post("/api/payroll/preview", headers=headers, files=inconsistent, data={"report_type": "vacation"})
        self.assertEqual(error.status_code, 422)
        self.assertIn("não confere com o total geral", error.json()["detail"])
