import unittest
from fastapi.testclient import TestClient

from app.api.activity_routes import _write_activity_sync
from app.auth import create_access_token
from app.database import get_connection
from app.main import app


class TestActivityMonitor(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        conn = get_connection()
        try:
            row = conn.execute("SELECT id, name, email, role FROM users WHERE role = 'ADMIN' LIMIT 1").fetchone()
            self.admin = dict(row)
        finally:
            conn.close()
        self.admin_headers = {"Authorization": f"Bearer {create_access_token(self.admin)}"}
        self.analyst_headers = {
            "Authorization": f"Bearer {create_access_token({'id': 'u_analyst_test', 'name': 'Analista', 'email': 'analista@test.com', 'role': 'ANALYST'})}"
        }

    def test_heartbeat_online_and_admin_logs(self):
        hb = self.client.post(
            "/api/activity/heartbeat",
            json={"module": "Conciliação Bancária"},
            headers=self.admin_headers,
        )
        self.assertEqual(hb.status_code, 200)
        data = hb.json()
        self.assertGreaterEqual(data["online_count"], 1)
        self.assertTrue(any(u["id"] == self.admin["id"] and u["current_module"] == "Conciliação Bancária" for u in data["online_users"]))

        # Write a deterministic activity log and verify Admin can read it
        _write_activity_sync(
            self.admin["id"],
            self.admin["name"],
            self.admin["email"],
            "CONDOMINIO_PROCESSAR",
            "EMPRESAS",
            "Teste de atividade Condomínio",
        )

        logs_res = self.client.get("/api/activity/logs?module=EMPRESAS", headers=self.admin_headers)
        self.assertEqual(logs_res.status_code, 200)
        logs_data = logs_res.json()
        self.assertTrue(any(l["details"] == "Teste de atividade Condomínio" for l in logs_data["logs"]))

        # Analyst cannot access /api/activity/logs (403)
        conn = get_connection()
        try:
            with conn:
                conn.execute(
                    "INSERT OR REPLACE INTO users (id, name, email, password_hash, role, is_active, created_at) VALUES (?, ?, ?, ?, 'ANALYST', 1, '2026-01-01')",
                    ("u_analyst_test", "Analista", "analista@test.com", "x"),
                )
        finally:
            conn.close()
        try:
            denied = self.client.get("/api/activity/logs", headers=self.analyst_headers)
            self.assertEqual(denied.status_code, 403)
        finally:
            conn = get_connection()
            try:
                with conn:
                    conn.execute("DELETE FROM users WHERE id = 'u_analyst_test'")
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
