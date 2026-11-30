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

    def test_bank_reconciliations_list_endpoint(self):
        res = self.client.get("/api/bank/reconciliations")
        self.assertEqual(res.status_code, 200)
        self.assertIsInstance(res.json(), list)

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

        # Must execute in under 2.5 seconds (previously took > 120s due to O(N^2))
        self.assertLess(elapsed, 2.5, f"Reconciliation took {elapsed:.2f}s, expected < 2.5s!")
        self.assertEqual(result["summary"]["reconciled_count"], 2500)
        self.assertEqual(result["summary"]["open_invoices_count"], 0)
        self.assertEqual(result["summary"]["unreconciled_payments_count"], 0)

if __name__ == "__main__":
    unittest.main()
