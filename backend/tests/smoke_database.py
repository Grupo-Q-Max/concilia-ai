"""Run against the disposable MySQL and PostgreSQL instances created by CI."""

import json
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from app.admin import save_admin
from app.database import database_engine, get_connection
from app.main import app


def upload_ledger(client, headers, filename):
    content = (Path(__file__).parent / "fixtures" / filename).read_bytes()
    files = {"file": (filename, content, "text/csv")}
    mapping = json.dumps({"date": 0, "history": 1, "debit": 2, "credit": 3, "balance": 4})
    preview = client.post("/api/import/validate", headers=headers, files=files, data={
        "header_row": "4", "mapping_json": mapping,
    })
    assert preview.status_code == 200 and preview.json()["valid"], preview.text
    uploaded = client.post("/api/upload", headers=headers, files=files, data={
        "header_row": "4",
        "column_mapping": mapping,
        "mapping_fingerprint": preview.json()["mapping_fingerprint"],
    })
    assert uploaded.status_code == 200, uploaded.text
    return uploaded.json()["job_id"]


if __name__ == "__main__":
    email = f"{uuid4().hex}@example.test"
    password = "disposable-account-password"
    save_admin(email, "Banco de teste", password)
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200, health.text
        assert health.json()["database"] == database_engine()
        login = client.post("/api/auth/login", json={"email": email, "password": password})
        assert login.status_code == 200, login.text
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        jobs = client.get("/api/jobs", headers=headers)
        assert jobs.status_code == 200, jobs.text
        assert jobs.json() == [], jobs.text

        previous_job = upload_ledger(client, headers, "razao-outubro.csv")
        result = client.get(f"/api/reconciliation/{previous_job}/summary?include_reconciled=true", headers=headers)
        assert result.status_code == 200, result.text
        summary = result.json()
        assert len(summary["reconciled"]) == 1, summary["reconciled"]
        assert Decimal(summary["summary"]["composition_v3"]["total"]) == Decimal("-90.00")

        full_report = client.get(f"/api/reconciliation/{previous_job}/export/excel", headers=headers)
        assert full_report.status_code == 200 and full_report.content.startswith(b"PK"), full_report.status_code
        pdf_report = client.get(f"/api/reconciliation/{previous_job}/export/pdf", headers=headers)
        assert pdf_report.status_code == 200 and pdf_report.content.startswith(b"%PDF"), pdf_report.status_code

        report = client.get(f"/api/reconciliation/{previous_job}/export/tab/composition", headers=headers)
        assert report.status_code == 200, report.status_code
        job = upload_ledger(client, headers, "razao-novembro.csv")
        opening_url = f"/api/reconciliation/{job}/opening"
        files = {"file": ("composicao.xlsx", report.content, report.headers["content-type"])}
        preview = client.post(f"{opening_url}/preview", headers=headers, files=files)
        assert preview.status_code == 200, preview.text
        columns = preview.json()["mapping"]
        assert preview.json()["sheet_name"] == "Composicao", preview.json()
        mapping = json.dumps({
            **{key: columns[key] for key in ("date", "history", "nf", "supplier")},
            "open_amount": columns["signed_amount"],
        })
        header_row = str(preview.json()["header_row"])
        checked = client.post(f"{opening_url}/validate", headers=headers, files=files, data={
            "header_row": header_row, "mapping_json": mapping,
        })
        assert checked.status_code == 200 and checked.json()["difference"] == "0.00", checked.text
        attached = client.post(opening_url, headers=headers, files=files, data={
            "header_row": header_row, "column_mapping": mapping,
        })
        assert attached.status_code == 200 and attached.json()["count"] == 1, attached.text
        result = client.get(f"/api/reconciliation/{job}/summary", headers=headers)
        assert result.status_code == 200, result.text
        composition = result.json()["summary"]["composition_v3"]
        assert composition["opening_complete"] and Decimal(composition["total"]) == Decimal("-115.00"), composition

        undone = client.post(f"/api/reconciliation/{previous_job}/undo-match", headers=headers, json={
            "match_id": summary["reconciled"][0]["id"],
            "origin": "CURRENT",
            "reason": "Conferência da transação de teste",
            "confirm": True,
        })
        assert undone.status_code == 200, undone.text
        assert Decimal(undone.json()["composition_total"]) == Decimal("-90.00"), undone.json()

        # Fill the pool so reads and writes use different connections, as with concurrent users.
        pooled = [get_connection() for _ in range(9)]
        for conn in pooled:
            conn.close()
        base = f"/api/reconciliation/{previous_job}"
        pair = summary["reconciled"][0]
        invoice = next(row for row in client.get(f"{base}/open", headers=headers).json()
                       if row["id"] == pair["invoice_trans_id"])
        payment = next(row for row in client.get(f"{base}/divergences", headers=headers).json()["unmapped_debits"]
                       if row["id"] == pair["payment_trans_id"])
        for _ in range(10):
            suggestions = client.get(f"{base}/opening-suggestions", headers=headers)
            assert suggestions.status_code == 200, suggestions.text
        matched = client.post(f"{base}/manual-match", headers=headers, json={
            "invoice_trans_id": invoice["id"],
            "payment_trans_id": payment["id"],
            "expected_invoice_remaining": invoice["remaining_amount"],
            "expected_payment_remaining": payment["remaining_amount"],
            "confirm_review": True,
        })
        assert matched.status_code == 200, matched.text
        expected = Decimal(matched.json()["invoice_remaining"])
        for _ in range(20):
            rows = client.get(f"{base}/open", headers=headers).json()
            remaining = next((Decimal(row["remaining_amount"]) for row in rows if row["id"] == invoice["id"]), Decimal(0))
            assert remaining == expected, f"Nota conciliada voltou com saldo {remaining}; esperado {expected}."
    print(f"{database_engine()}: importação, conciliação, exportação, saldo anterior e desfazimento validados.")
