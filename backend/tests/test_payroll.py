import json
from io import BytesIO
from uuid import uuid4
from unittest import TestCase

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from app.main import app
from app.auth import create_access_token, hash_password
from app.database import get_connection, init_db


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
        init_db()
        user_id = uuid4().hex
        user = {"id": user_id, "name": "Teste Folha", "email": f"{user_id}@example.test", "role": "ANALYST"}
        conn = get_connection()
        try:
            conn.execute(
                "INSERT INTO users (id, name, email, password_hash, role, is_active, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (user["id"], user["name"], user["email"], hash_password(uuid4().hex), user["role"], 1, "2026-10-01T00:00:00"),
            )
            conn.commit()
        finally:
            conn.close()
        headers = {"Authorization": f"Bearer {create_access_token(user)}"}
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
