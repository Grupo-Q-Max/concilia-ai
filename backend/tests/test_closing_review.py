import csv
import io
import json
from pathlib import Path
from unittest import TestCase

from fastapi.testclient import TestClient

from app.config import UPLOAD_DIR
from app.database import get_connection
from app.main import app
from tests.support import auth_headers, create_test_user


FIXTURES = Path(__file__).with_name("fixtures")


class ClosingReviewTests(TestCase):
    def setUp(self):
        self.user = create_test_user()
        self.headers = auth_headers(self.user)
        self.client = self.enterContext(TestClient(app))

    def request(self, method, route, **kwargs):
        return self.client.request(method, "/api" + route, headers=self.headers, **kwargs)

    def upload(self, name, content):
        result = self.request("POST", "/upload", files={"file": (name, content, "text/csv")})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()["job_id"]

    def test_split_batch_keeps_physical_lines_and_shared_file(self):
        name = "razao-multicontas.csv"
        content = (FIXTURES / name).read_bytes()
        files = {"file": (name, content, "text/csv")}
        preview = self.request("POST", "/import/preview", files=files, data={"offer_accounts": "true"})
        self.assertEqual(preview.status_code, 200, preview.text)
        accounts = preview.json()["accounts"]
        self.assertEqual([account["transaction_count"] for account in accounts], [1, 1, 0])
        codes = [account["code"] for account in accounts]
        response = self.request("POST", "/import/accounts", files=files, data={"account_codes": codes, "file_hash": "old"})
        self.assertEqual(response.status_code, 409, response.text)
        invalid_files = {"file": (name, content.replace(b"35,00;;35,00", b"35,00;;42,00"), "text/csv")}
        invalid = self.request("POST", "/import/preview", files=invalid_files, data={"offer_accounts": "true"}).json()
        self.assertTrue(invalid["accounts"][1]["error"])
        response = self.request("POST", "/import/accounts", files=invalid_files, data={"account_codes": codes, "file_hash": invalid["file_hash"]})
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.request("GET", "/jobs").json(), [])
        imported = self.request("POST", "/import/accounts", files=files, data={"account_codes": codes, "file_hash": preview.json()["file_hash"]})
        self.assertEqual(imported.status_code, 200, imported.text)
        first, second, empty = [job["id"] for job in imported.json()["jobs"]]
        self.assertEqual(len(self.request("GET", "/jobs").json()), 3)
        rows = self.request("GET", f"/reconciliation/{second}/transactions").json()
        self.assertEqual([(row["source_filename"], row["source_row"], row["amount"]) for row in rows], [(name, 10, "35.00")])
        summary = self.request("GET", f"/reconciliation/{empty}/summary").json()["summary"]
        self.assertTrue(summary["composition_v3"]["valid"])
        self.assertEqual(summary["composition_v3"]["total"], "12.00")
        conn = get_connection()
        try:
            paths = {Path(row["file_path"]) for row in conn.execute("SELECT file_path FROM jobs WHERE user_id = ?", (self.user["id"],))}
        finally:
            conn.close()
        shared, = paths
        self.assertEqual(shared.parent, UPLOAD_DIR)
        self.assertTrue(shared.is_file())
        self.assertEqual(self.request("DELETE", f"/history/{first}").status_code, 200)
        self.assertTrue(shared.is_file())
        for job in (second, empty):
            reprocessed = self.request("POST", f"/reconciliation/{job}/reprocess")
            self.assertEqual(reprocessed.status_code, 200, reprocessed.text)
        self.assertEqual(self.request("DELETE", "/history").status_code, 200)
        self.assertFalse(shared.exists())

    def test_month_comparison_requires_evidence_and_scopes_modules(self):
        prior = self.upload("outubro.csv", (FIXTURES / "razao-outubro.csv").read_bytes())
        data = io.StringIO()
        csv.writer(data, delimiter=";").writerows([
            ["Empresa: Empresa Sintetica CNPJ 10.001.000/0001-00", "", "", "", ""],
            ["Conta: 2.1.30.100.000", "", "", "", ""],
            ["Período: 01/11/2026 - 30/11/2026", "", "", "", ""],
            ["", "SALDO ANTERIOR", "", "", "-90,00"],
            ["Data", "Histórico", "Débito", "Crédito", "Saldo"],
            ["03/11/2026", "NOTA FISCAL 100013 FORNECEDOR GAMA", "", "25,00", "-115,00"],
            ["04/11/2026", "PAGTO NF 100012 FORNECEDOR BETA", "90,00", "", "-25,00"],
        ])
        current = self.upload("novembro.csv", data.getvalue().encode())
        target = f"/reconciliation/{current}/closing-review"
        response = self.request("GET", target)
        self.assertEqual(response.status_code, 200, response.text)
        comparison = response.json()["comparison"]
        self.assertEqual(comparison["previous_job_id"], prior)
        self.assertFalse(comparison["complete"])
        self.assertEqual([row["nf"] for row in comparison["groups"]["unconfirmed"]], ["100012"])
        self.assertEqual(comparison["groups"]["settled"], [])
        transactions = self.request("GET", f"/reconciliation/{current}/transactions").json()
        payment = next(row for row in transactions if row["trans_type"] == "DEBIT")
        opening = "Data;Histórico;Valor\n08/10/2026;NOTA FISCAL 100012 FORNECEDOR BETA;90,00\n".encode("utf-8-sig")
        attached = self.request("POST", f"/reconciliation/{current}/opening", files={"file": ("saldo.csv", opening, "text/csv")})
        self.assertEqual(attached.status_code, 200, attached.text)
        pending, = self.request("GET", f"/reconciliation/{current}/divergences").json()["opening_pending"]
        matched = self.request("POST", f"/reconciliation/{current}/opening-approve", json={
            "opening_index": 0, "payment_trans_id": payment["id"], "opening_hash": pending["opening"]["hash"],
            "expected_opening": "90.00", "expected_payment": "90.00", "manual": True, "confirm_review": True,
        })
        self.assertEqual(matched.status_code, 200, matched.text)
        conn = get_connection()
        try:
            with conn:
                conn.execute("""INSERT INTO bank_reconciliations
                    (id, job_id, user_id, period, bank_name, status, result_json, created_at)
                    VALUES ('teste-banco-fechamento', ?, ?, '01/11/2026 a 30/11/2026', 'Banco Teste', 'DIVERGENTE', ?, '2026-11-05')""",
                    (current, self.user["id"], json.dumps({"movements_summary": {"pending_items": 2}})))
                conn.execute("""INSERT INTO payroll_closing_reviews
                    VALUES (?, '10001000000100', '2026-11', 'movements', 4, 3, '2026-11-05')""", (self.user["id"],))
        finally:
            conn.close()
        response = self.request("GET", target)
        self.assertEqual(response.status_code, 200, response.text)
        scope = response.json()
        self.assertEqual(scope["competence"], "2026-11")
        self.assertFalse(scope["accounts"][0]["opening_pending"])
        self.assertEqual(scope["bank"][0]["pending_count"], 2)
        self.assertEqual(scope["payroll"][0]["pending_count"], 3)
        comparison = scope["comparison"]
        self.assertTrue(comparison["complete"])
        self.assertEqual([row["nf"] for row in comparison["groups"]["new"]], ["100013"])
        settled, = comparison["groups"]["settled"]
        self.assertEqual((settled["nf"], settled["payments"][0]["reconciled_amount"]), ("100012", "90.00"))
        self.assertEqual(self.client.get("/api" + target, headers=auth_headers(create_test_user())).status_code, 403)
