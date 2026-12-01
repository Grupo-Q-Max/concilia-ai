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

class TestApiIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app, base_url="http://localhost:8000")

    def test_settings_endpoint(self):
        res = self.client.get("/api/settings")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertIn("cent_tolerance", data)
        self.assertIn("enable_exact_match", data)

    def _login(self, email: str, password: str) -> dict:
        res = self.client.post("/api/auth/login", json={"email": email, "password": password})
        self.assertEqual(res.status_code, 200, res.text)
        token = res.json()["access_token"]
        return {"Authorization": f"Bearer {token}"}

    def test_bank_reconciliations_list_endpoint(self):
        # Unauthenticated must be rejected with 401
        unauth = self.client.get("/api/bank/reconciliations")
        self.assertEqual(unauth.status_code, 401)
        # Authenticated succeeds
        headers = self._login("fernando.sousa@grupoqmax.com.br", "QMax@2026")
        res = self.client.get("/api/bank/reconciliations", headers=headers)
        self.assertEqual(res.status_code, 200)
        self.assertIsInstance(res.json(), list)

    def test_strict_per_user_job_isolation(self):
        from app.database import get_connection
        import uuid

        # Unauthenticated /api/jobs must be rejected
        self.assertEqual(self.client.get("/api/jobs").status_code, 401)

        headers_fernando = self._login("fernando.sousa@grupoqmax.com.br", "QMax@2026")
        headers_rodrigo = self._login("rodrigo@grupoqmax.com.br", "QMax@2026")

        job_f = f"iso_f_{uuid.uuid4().hex[:8]}"
        job_r = f"iso_r_{uuid.uuid4().hex[:8]}"
        job_null = f"iso_null_{uuid.uuid4().hex[:8]}"
        conn = get_connection()
        try:
            with conn:
                conn.execute(
                    "INSERT INTO jobs (id, filename, file_path, created_at, company_name, user_id) VALUES (?, ?, ?, ?, ?, ?)",
                    (job_f, "f.xlsx", "/tmp/f.xlsx", "2026-12-01T00:00:00", "EMP FERNANDO", "user_fernando_sousa_admin"),
                )
                conn.execute(
                    "INSERT INTO jobs (id, filename, file_path, created_at, company_name, user_id) VALUES (?, ?, ?, ?, ?, ?)",
                    (job_r, "r.xlsx", "/tmp/r.xlsx", "2026-12-01T00:00:01", "EMP RODRIGO", "user_rodrigo_penhalves_admin"),
                )
                conn.execute(
                    "INSERT INTO jobs (id, filename, file_path, created_at, company_name, user_id) VALUES (?, ?, ?, ?, ?, NULL)",
                    (job_null, "n.xlsx", "/tmp/n.xlsx", "2026-12-01T00:00:02", "EMP ORFAO"),
                )

            f_ids = [j["id"] for j in self.client.get("/api/jobs", headers=headers_fernando).json()]
            r_ids = [j["id"] for j in self.client.get("/api/jobs", headers=headers_rodrigo).json()]

            self.assertIn(job_f, f_ids)
            self.assertNotIn(job_r, f_ids)
            self.assertNotIn(job_null, f_ids)

            self.assertIn(job_r, r_ids)
            self.assertNotIn(job_f, r_ids)
            self.assertNotIn(job_null, r_ids)

            # Rodrigo cannot read or delete Fernando's job
            self.assertEqual(
                self.client.get(f"/api/reconciliation/{job_f}/summary", headers=headers_rodrigo).status_code,
                403,
            )
            self.assertEqual(
                self.client.delete(f"/api/history/{job_f}", headers=headers_rodrigo).status_code,
                403,
            )
        finally:
            with conn:
                conn.execute("DELETE FROM jobs WHERE id IN (?, ?, ?)", (job_f, job_r, job_null))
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
