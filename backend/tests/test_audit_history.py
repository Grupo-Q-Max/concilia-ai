from datetime import datetime, timedelta
from io import BytesIO
from unittest import TestCase
from uuid import uuid4

from fastapi.testclient import TestClient
from openpyxl import Workbook

from app.api.audit_history_routes import purge_audit_history
from app.auth import create_access_token, hash_password
from app.database import get_connection
from app.main import app


def _auth():
    identifier = uuid4().hex
    user = {
        "id": identifier,
        "name": "Pessoa de teste",
        "email": f"{identifier}@example.test",
        "role": "ANALYST",
        "password_hash": hash_password(uuid4().hex),
    }
    conn = get_connection()
    try:
        with conn:
            conn.execute(
                """INSERT INTO users (id, name, email, password_hash, role, is_active, created_at)
                   VALUES (?, ?, ?, ?, ?, 1, '2026-01-01T00:00:00Z')""",
                (user["id"], user["name"], user["email"], user["password_hash"], user["role"]),
            )
    finally:
        conn.close()
    return {"Authorization": f"Bearer {create_access_token(user)}"}


def _dre():
    workbook = Workbook()
    workbook.active.title = "D.R.E."
    workbook.active.append(["Descrição", "Saldo", "Total"])
    workbook.active.append(["Custos", None, -20])
    workbook.active.append(["Insumos", -20, None])
    with BytesIO() as output:
        workbook.save(output)
        workbook.close()
        return output.getvalue()


def _date(raw):
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))


class TestAuditHistory(TestCase):
    def test_completed_audits_are_reopened_only_by_owner_and_expire(self):
        owner = _auth()
        other = _auth()
        files = {"file": ("dre.xlsx", _dre())}
        url = "/api/audit/history"

        with TestClient(app) as client:
            self.assertEqual(client.get(url).status_code, 401)
            audit = client.post("/api/audit/documents", data={"save_history": "true"}, headers=owner, files=files)
            self.assertEqual(audit.status_code, 200, audit.text)
            result = audit.json()

        saved = result["saved"]
        item_url = f"{url}/{saved['id']}"
        self.assertEqual(_date(saved["expires_at"]) - _date(saved["created_at"]), timedelta(days=3))
        self.assertEqual(saved["filename"], "dre.xlsx")

        client = TestClient(app)
        self.assertEqual(client.get(url, headers=other).json(), [])
        self.assertEqual(client.get(item_url, headers=other).status_code, 404)
        self.assertEqual(client.post(item_url + "/extend", headers=other).status_code, 404)
        self.assertEqual(client.delete(item_url, headers=other).status_code, 404)

        self.assertEqual(client.get(url, headers=owner).json(), [saved])
        reopened = client.get(item_url, headers=owner)
        self.assertEqual(reopened.status_code, 200)
        self.assertEqual(reopened.json(), {**saved, "reports": result["reports"]})
        extended = client.post(item_url + "/extend", headers=owner)
        self.assertEqual(extended.status_code, 200)
        self.assertEqual(_date(extended.json()["expires_at"]) - _date(saved["expires_at"]), timedelta(days=3))

        conn = get_connection()
        try:
            with conn:
                conn.execute("UPDATE audit_document_runs SET expires_at = '2000-01-01T00:00:00Z' WHERE id = ?", (saved["id"],))
        finally:
            conn.close()
        self.assertEqual(client.get(item_url, headers=owner).status_code, 404)
        self.assertEqual(client.post(item_url + "/extend", headers=owner).status_code, 404)
        self.assertEqual(client.get(url, headers=owner).json(), [])
        purge_audit_history()
        conn = get_connection()
        try:
            self.assertIsNone(conn.execute("SELECT id FROM audit_document_runs WHERE id = ?", (saved["id"],)).fetchone())
        finally:
            conn.close()

        second = client.post("/api/audit/documents", data={"save_history": "true"}, headers=owner, files=files)
        self.assertEqual(second.status_code, 200)
        second_url = f"{url}/{second.json()['saved']['id']}"
        self.assertEqual(client.delete(second_url, headers=owner).status_code, 200)
        self.assertEqual(client.get(second_url, headers=owner).status_code, 404)
