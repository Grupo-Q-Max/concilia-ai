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
