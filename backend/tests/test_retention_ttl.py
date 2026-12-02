import json
import unittest
import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.auth import create_access_token
from app.database import get_connection
from app.main import app


class TestRetentionTTLForJobsAndBank(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        conn = get_connection()
        try:
            row = conn.execute("SELECT id, name, email, role FROM users LIMIT 1").fetchone()
            self.user = dict(row)
        finally:
            conn.close()
        token = create_access_token(self.user)
        self.headers = {"Authorization": f"Bearer {token}"}

    def test_job_3day_retention_extend_and_auto_purge(self):
        now = datetime.now(timezone.utc)
        active_id = f"job_ttl_{uuid.uuid4().hex[:8]}"
        expired_id = f"job_exp_{uuid.uuid4().hex[:8]}"
        active_exp = (now + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
        expired_exp = (now - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")

        conn = get_connection()
        try:
            with conn:
                for jid, exp in [(active_id, active_exp), (expired_id, expired_exp)]:
                    conn.execute(
                        """
                        INSERT INTO jobs (
                            id, filename, file_path, created_at, company_name, period,
                            status, user_id, expires_at, extensions_count
                        ) VALUES (?, ?, ?, ?, ?, ?, 'PROCESSED', ?, ?, 0)
                        """,
                        (jid, f"{jid}.xlsx", f"/tmp/{jid}.xlsx", now.isoformat(), "TESTE", "09/2026", self.user["id"], exp),
                    )
        finally:
            conn.close()

        # Listing should auto-purge expired_id and return active_id with retention fields
        res = self.client.get("/api/jobs", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        ids = {j["id"]: j for j in res.json()}
        self.assertIn(active_id, ids)
        self.assertNotIn(expired_id, ids)
        self.assertGreaterEqual(ids[active_id]["hours_remaining"], 70.0)

        # Extend by +3 days
        ext = self.client.post(f"/api/jobs/{active_id}/extend", json={"days": 3}, headers=self.headers)
        self.assertEqual(ext.status_code, 200)
        ext_data = ext.json()
        self.assertEqual(ext_data["extensions_count"], 1)
        self.assertGreaterEqual(ext_data["days_remaining"], 5)

        # Cleanup
        conn = get_connection()
        try:
            with conn:
                conn.execute("DELETE FROM jobs WHERE id = ?", (active_id,))
        finally:
            conn.close()

    def test_bank_reconciliation_3day_retention_extend_and_delete(self):
        now = datetime.now(timezone.utc)
        rec_id = f"bank_ttl_{uuid.uuid4().hex[:8]}"
        exp_id = f"bank_exp_{uuid.uuid4().hex[:8]}"
        active_exp = (now + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
        expired_exp = (now - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")

        conn = get_connection()
        try:
            with conn:
                for rid, exp in [(rec_id, active_exp), (exp_id, expired_exp)]:
                    conn.execute(
                        """
                        INSERT INTO bank_reconciliations (
                            id, user_id, company_name, bank_name, statement_filename,
                            ledger_filename, status, result_json, created_at, expires_at, extensions_count
                        ) VALUES (?, ?, 'TESTE', 'ITAU', 'ext.pdf', 'raz.xlsx', 'CONCILIADO', ?, ?, ?, 0)
                        """,
                        (rid, self.user["id"], json.dumps({"reconcile_id": rid}), now.isoformat(), exp),
                    )
        finally:
            conn.close()

        # Listing should auto-purge exp_id and return rec_id
        res = self.client.get("/api/bank/reconciliations", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        ids = {r["id"]: r for r in res.json()}
        self.assertIn(rec_id, ids)
        self.assertNotIn(exp_id, ids)
        self.assertGreaterEqual(ids[rec_id]["hours_remaining"], 70.0)

        # Extend by +3 days
        ext = self.client.post(f"/api/bank/reconciliations/{rec_id}/extend", json={"days": 3}, headers=self.headers)
        self.assertEqual(ext.status_code, 200)
        ext_data = ext.json()
        self.assertEqual(ext_data["extensions_count"], 1)
        self.assertGreaterEqual(ext_data["days_remaining"], 5)

        # Delete via API
        del_res = self.client.delete(f"/api/bank/reconciliations/{rec_id}", headers=self.headers)
        self.assertEqual(del_res.status_code, 200)
        self.assertTrue(del_res.json()["success"])


if __name__ == "__main__":
    unittest.main()
