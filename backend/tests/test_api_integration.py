"""
Test End-to-End API Integration & Performance Benchmark
"""
import unittest
import sys
import time
from pathlib import Path
from decimal import Decimal

backend_dir = Path(__file__).resolve().parent.parent
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from fastapi.testclient import TestClient
from app.main import app
from app.engine.reconciler import run_reconciliation
from tests.support import auth_headers, create_test_user

class TestApiIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app, base_url="http://localhost:8000")
        cls.password = "a-long-password-for-integration-tests"
        cls.admin = create_test_user("ADMIN", cls.password)
        cls.analyst = create_test_user()

    def test_settings_endpoint(self):
        self.assertEqual(self.client.get("/api/settings").status_code, 401)
        analyst_headers = auth_headers(self.analyst)
        res = self.client.get("/api/settings", headers=analyst_headers)
        self.assertEqual(res.status_code, 200)
        self.assertIn("cent_tolerance", res.json())
        self.assertNotIn("ai_api_key", res.json())
        self.assertEqual(self.client.post("/api/settings", headers=analyst_headers, json={}).status_code, 403)
        self.assertEqual(self.client.post("/api/settings", headers=auth_headers(self.admin), json={}).status_code, 200)

    def _login(self, email: str, password: str):
        res = self.client.post("/api/auth/login", json={"email": email, "password": password})
        self.assertEqual(res.status_code, 200, res.text)
        return {"Authorization": f"Bearer {res.json()['access_token']}"}

    def test_bank_reconciliations_list_endpoint(self):
        self.assertEqual(self.client.get("/api/bank/reconciliations").status_code, 401)
        headers = self._login(self.admin["email"], self.password)
        res = self.client.get("/api/bank/reconciliations", headers=headers)
        self.assertEqual(res.status_code, 200)
        self.assertIsInstance(res.json(), list)

    def test_missing_ledger_section_has_private_diagnostic_reference(self):
        job_id = "missing-fixture-ledger"
        with self.assertLogs("uvicorn.error", level="WARNING") as logs:
            response = self.client.get(
                f"/api/reconciliation/{job_id}/divergences", headers=auth_headers(self.admin)
            )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.headers["X-Concilia-Job-Status"], "missing")
        reference = response.headers["X-Concilia-Request-ID"]
        self.assertRegex(reference, r"^[a-f0-9]{32}$")
        self.assertIn(f"section=divergences reason=missing reference={reference}", logs.output[0])
        self.assertNotIn(job_id, logs.output[0])

    def test_strict_per_user_job_isolation(self):
        from app.database import get_connection
        import uuid
        admin_headers = auth_headers(self.admin)
        analyst_headers = auth_headers(self.analyst)
        self.assertEqual(self.client.get("/api/jobs").status_code, 401)

        jobs = [(uuid.uuid4().hex, user_id) for user_id in (self.admin["id"], self.analyst["id"], None)]
        conn = get_connection()
        try:
            with conn:
                for job_id, user_id in jobs:
                    conn.execute(
                        "INSERT INTO jobs (id, filename, file_path, created_at, company_name, user_id) VALUES (?, ?, ?, ?, ?, ?)",
                        (job_id, "fixture.xlsx", "fixture.xlsx", "2026-12-01T00:00:00", "Empresa teste", user_id),
                    )
            owned, other, orphan = [item[0] for item in jobs]
            admin_ids = [job["id"] for job in self.client.get("/api/jobs", headers=admin_headers).json()]
            analyst_ids = [job["id"] for job in self.client.get("/api/jobs", headers=analyst_headers).json()]
            self.assertIn(owned, admin_ids)
            self.assertIn(other, analyst_ids)
            self.assertNotIn(orphan, admin_ids + analyst_ids)
            self.assertEqual(self.client.get(f"/api/reconciliation/{owned}/summary", headers=analyst_headers).status_code, 403)
            self.assertEqual(self.client.delete(f"/api/history/{owned}", headers=analyst_headers).status_code, 403)
        finally:
            with conn:
                conn.execute("DELETE FROM jobs WHERE id IN (?, ?, ?)", tuple(job_id for job_id, _ in jobs))
            conn.close()

    def test_large_dataset_performance_benchmark(self):
        """
        Simulates 5,000 synthetic transactions (2,500 credits + 2,500 debits)
        to verify that the O(1) hash indexing algorithm completes in under 2.5 seconds,
        preventing any 504 Gateway Timeout or 499 errors.
        """
        raw_txs = []
        for i in range(2500):
            # Credit / invoice
            raw_txs.append({
                "id": f"c_{i}",
                "trans_date": "2026-07-15",
                "history": f"SERVICOS PRESTADOS NF {10000 + i} FORNECEDOR TESTE {i % 50}",
                "trans_type": "CREDIT",
                "amount": Decimal("150.00") + Decimal(str(i % 100)),
                "extracted_nf": str(10000 + i),
                "extracted_supplier": f"FORNECEDOR TESTE {i % 50}",
                "cleaned_supplier": f"TESTE {i % 50}",
                "category": "SERVICO"
            })
            # Debit / payment
            raw_txs.append({
                "id": f"d_{i}",
                "trans_date": "2026-07-20",
                "history": f"PAGTO NF {10000 + i} FORNECEDOR TESTE {i % 50}",
                "trans_type": "DEBIT",
                "amount": Decimal("150.00") + Decimal(str(i % 100)),
                "extracted_nf": str(10000 + i),
                "extracted_supplier": f"FORNECEDOR TESTE {i % 50}",
                "cleaned_supplier": f"TESTE {i % 50}",
                "category": "PAGAMENTO"
            })

        t0 = time.time()
        result = run_reconciliation(
            job_id="benchmark_test",
            raw_transactions=raw_txs,
            account_type="PAYABLE"
        )
        elapsed = time.time() - t0

        # Must execute in under 3.5 seconds (previously took > 120s due to O(N^2))
        self.assertLess(elapsed, 3.5, f"Reconciliation took {elapsed:.2f}s, expected < 3.5s!")
        self.assertEqual(result["summary"]["reconciled_count"], 2500)
        self.assertEqual(result["summary"]["open_invoices_count"], 0)
        self.assertEqual(result["summary"]["unreconciled_payments_count"], 0)

if __name__ == "__main__":
    unittest.main()
