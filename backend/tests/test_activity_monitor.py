import unittest
from fastapi.testclient import TestClient

from app.api.activity_routes import _write_activity_sync
from tests.support import auth_headers, create_test_user
from app.main import app


class TestActivityMonitor(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.admin = create_test_user("ADMIN")
        self.admin_headers = auth_headers(self.admin)
        self.analyst_headers = auth_headers(create_test_user())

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

        denied = self.client.get("/api/activity/logs", headers=self.analyst_headers)
        self.assertEqual(denied.status_code, 403)


if __name__ == "__main__":
    unittest.main()
