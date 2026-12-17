import csv
import io
import json
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from app.database import get_connection, init_db
from app.engine.bank_reconciler import run_bank_reconciliation
from app.main import app


def source(month, initial, rows):
    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")
    writer.writerows([
        ["Empresa: Fixture CNPJ 10.001.000/0001-00", "", "", "", ""],
        ["Conta: 2.1.30.100.000", "", "", "", ""],
        [f"Período: 01/{month}/2026 - 28/{month}/2026", "", "", "", ""],
        ["", "SALDO ANTERIOR", "", "", initial],
        ["Data", "Histórico", "Débito", "Crédito", "Saldo"],
        *rows,
    ])
    return output.getvalue().encode("utf-8-sig")


class ReconciliationContinuityTests(TestCase):
    def setUp(self):
        sandbox = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("app.database.DB_PATH", sandbox / "data.db"))
        uploads = sandbox / "uploads"
        uploads.mkdir()
        self.enterContext(patch("app.api.routes.UPLOAD_DIR", uploads))
        init_db()
        self.enterContext(patch("app.auth.get_current_user", side_effect=lambda token: {
            "id": "other" if token == "Bearer other" else "owner",
            "name": "Usuário de teste",
        }))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.headers = {"Authorization": "Bearer owner"}

    def upload(self, name, content, continuation=None, headers=None):
        mapping = json.dumps({"date": 0, "history": 1, "debit": 2, "credit": 3, "balance": 4})
        file = {"file": (name, content, "text/csv")}
        validation = self.client.post("/api/import/validate", files=file, headers=self.headers, data={
            "header_row": 4, "mapping_json": mapping,
        })
        self.assertEqual(validation.status_code, 200, validation.text)
        self.assertTrue(validation.json()["valid"], validation.text)
        form = {
            "header_row": 4,
            "column_mapping": mapping,
            "mapping_fingerprint": validation.json()["mapping_fingerprint"],
        }
        if continuation:
            form["continue_job_id"] = continuation
        return self.client.post("/api/upload", files=file, data=form, headers=headers or self.headers)

    def get(self, job, suffix):
        response = self.client.get(f"/api/reconciliation/{job}/{suffix}", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_composition_source_uses_physical_rows_and_links_both_account_types(self):
        for account, receivable in (("2.1.30.100.000", False), ("1.1.2.01.000001", True)):
            with self.subTest(account=account):
                workbook = Workbook()
                sheet = workbook.active
                sheet.append(["Empresa: Fixture CNPJ 10.001.000/0001-00"])
                sheet.append([f"Conta: {account}"])
                sheet.append(["Período: 01/10/2026 - 28/10/2026"])
                sheet.append([None, "SALDO ANTERIOR", None, None, 0])
                sheet.append(["Data", "Histórico", "Débito", "Crédito", "Saldo"])
                sheet.append(["01/10/2026", "NOTA FISCAL 70001 ALFA", 90 if receivable else None,
                              None if receivable else 90, 90 if receivable else -90])
                sheet.append([None] * 5)
                sheet.append(["03/10/2026", "MOVIMENTO OUTRO NOME", None if receivable else 40,
                              40 if receivable else None, 50 if receivable else -50])
                source_file = io.BytesIO()
                workbook.save(source_file)
                workbook.close()
                uploaded = self.client.post("/api/upload", headers=self.headers, files={
                    "file": ("razão.xlsx", source_file.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
                })
                self.assertEqual(uploaded.status_code, 200, uploaded.text)
                job = uploaded.json()["job_id"]
                invoice, = self.get(job, "open")
                payment, = self.get(job, "divergences")["unmapped_debits"]
                matched = self.client.post(f"/api/reconciliation/{job}/manual-match", headers=self.headers, json={
                    "invoice_trans_id": invoice["id"],
                    "payment_trans_id": payment["id"],
                    "expected_invoice_remaining": invoice["remaining_amount"],
                    "expected_payment_remaining": payment["remaining_amount"],
                    "notes": "Comprovante da baixa parcial",
                    "confirm_review": True,
                })
                self.assertEqual(matched.status_code, 200, matched.text)
                summary = self.get(job, "summary?include_reconciled=true")["summary"]
                visible, = summary["composition_v3"]["rows"]
                self.assertEqual(visible["transaction_id"], invoice["id"])
                self.assertEqual(visible["remaining_amount"], "50.00")
                allocation, = summary["composition_v3"]["payment_details"]
                self.assertEqual(allocation["payment_trans_id"], payment["id"])
                self.assertEqual(allocation["reconciled_amount"], "40.00")
                sources = summary["composition_sources"]
                self.assertEqual(sources[invoice["id"]]["row_numbers"], [6])
                self.assertEqual(sources[payment["id"]]["row_numbers"], [8])
                self.assertEqual(sources[payment["id"]]["filename"], "razão.xlsx")

    def test_composition_export_preserves_detailed_opening_and_confirmed_payments(self):
        response = self.upload("outubro.csv", source("10", "-150,00", [
            ["01/10/2026", "NOTA FISCAL 70001 FORNECEDOR ALFA", "", "90,00", "-240,00"],
            ["03/10/2026", "PAGAMENTO OUTRO NOME", "90,00", "", "-150,00"],
        ]))
        self.assertEqual(response.status_code, 200, response.text)
        job = response.json()["job_id"]
        entries = [{
            "trans_date": "14/09/2026",
            "history": f"Lançamento do saldo anterior {i:03d}",
            "extracted_nf": str(12000 + i),
            "extracted_supplier": "EMPRESA DE TESTE DE EXPORTAÇÃO",
            "value": "-1.00",
        } for i in range(150)]
        conn = get_connection()
        with conn:
            conn.execute("INSERT INTO opening_compositions (job_id, payload) VALUES (?, ?)", (job, json.dumps(entries)))
        conn.close()

        invoice = self.get(job, "open")[0]
        payment = self.get(job, "divergences")["unmapped_debits"][0]
        match = self.client.post(f"/api/reconciliation/{job}/manual-match", headers=self.headers, json={
            "invoice_trans_id": invoice["id"],
            "payment_trans_id": payment["id"],
            "expected_invoice_remaining": invoice["remaining_amount"],
            "expected_payment_remaining": payment["remaining_amount"],
            "confirm_review": True,
            "notes": "Comprovante 459 conferido",
        })
        self.assertEqual(match.status_code, 200, match.text)

        export = self.client.get(f"/api/reconciliation/{job}/export/tab/composition", headers=self.headers)
        self.assertEqual(export.status_code, 200, export.text)
        self.assertTrue(export.headers["content-type"].startswith("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))
        workbook = load_workbook(io.BytesIO(export.content), read_only=True)
        self.addCleanup(workbook.close)
        summary = list(workbook["Resumo"].values)
        self.assertNotIn("opening_rows", summary[0])
        self.assertIn(-150, summary[1])
        self.assertEqual(workbook["Composicao"].max_row, 151)
        comp_rows = list(workbook["Composicao"].values)
        self.assertEqual(
            comp_rows[0][:11],
            (
                "Saldo final",
                "Data",
                "Histórico",
                "NF",
                "Saldo assinado",
                "Fornecedor",
                "Origem",
                "Valor original",
                "Total baixado",
                "Saldo residual",
                "Situação",
            ),
        )
        self.assertEqual(comp_rows[1][0], "=SUM(E2:E151)")
        self.assertEqual(comp_rows[1][1], "14/09/2026")
        self.assertIsNone(comp_rows[2][0])
        from app.engine.tab_export import format_br_date
        self.assertEqual(format_br_date("2026-10-08"), "08/10/2026")
        self.assertEqual(format_br_date("2026-10-08 12:30:00"), "08/10/2026")
        self.assertEqual(workbook["Saldo anterior residual"].max_row, 151)
        payments = list(workbook["Detalhamento das Baixas"].values)
        self.assertEqual(len(payments), 2)
        self.assertEqual(payments[1][payments[0].index("Valor desta baixa")], 90)
        self.assertIn("Comprovante 459 conferido", payments[1])

        next_ledger = self.upload("novembro.csv", source("11", "-150,00", [
            ["02/11/2026", "NOTA FISCAL 80001 FORNECEDOR BETA", "", "10,00", "-160,00"],
        ]))
        self.assertEqual(next_ledger.status_code, 200, next_ledger.text)
        opening_url = f"/api/reconciliation/{next_ledger.json()['job_id']}/opening"
        for export_path, sheet_name in (
            ("export/tab/composition", "Composicao"),
            ("export/excel", "Composicao do saldo"),
            ("export/tab/opening-suggestions", "Composicao anterior"),
        ):
            with self.subTest(sheet=sheet_name):
                report = export if sheet_name == "Composicao" else self.client.get(
                    f"/api/reconciliation/{job}/{export_path}", headers=self.headers
                )
                self.assertEqual(report.status_code, 200, report.text[:200])
                opening_file = {"file": ("composicao.xlsx", report.content, report.headers["content-type"])}
                preview = self.client.post(f"{opening_url}/preview", headers=self.headers, files=opening_file)
                self.assertEqual(preview.status_code, 200, preview.text)
                self.assertEqual(preview.json()["sheet_name"], sheet_name)
                detected = preview.json()["mapping"]
                mapping = json.dumps({
                    **{key: detected[key] for key in ("date", "history", "nf", "supplier")},
                    "open_amount": detected["signed_amount"],
                })
                header = str(preview.json()["header_row"])
                validated = self.client.post(f"{opening_url}/validate", headers=self.headers, files=opening_file, data={
                    "header_row": header, "mapping_json": mapping,
                })
                self.assertEqual(validated.status_code, 200, validated.text)
                self.assertEqual(validated.json()["difference"], "0.00")
                attached = self.client.post(opening_url, headers=self.headers, files=opening_file, data={
                    "header_row": header, "column_mapping": mapping,
                })
                self.assertEqual(attached.status_code, 200, attached.text)
                self.assertEqual(attached.json()["count"], 150)

    def test_receivable_suggestion_with_low_evidence_requires_individual_confirmation(self):
        ledger = source("10", "0,00", [
            ["01/10/2026", "NOTA FISCAL 70001 CLIENTE ALFA", "90,00", "", "90,00"],
            ["03/10/2026", "RECEBIMENTO OUTRO NOME", "", "90,00", "0,00"],
        ]).replace(b"2.1.30.100.000", b"1.1.2.01.000001")
        response = self.upload("outubro.csv", ledger)
        self.assertEqual(response.status_code, 200, response.text)
        job = response.json()["job_id"]
        self.assertEqual(self.get(job, "summary")["job"]["account_type"], "RECEIVABLE")
        item, = self.get(job, "suggestions?stage=5")["items"]
        self.assertEqual(item["category"], "BAIXA_EVIDENCIA")
        self.assertFalse(item["batch_eligible"])
        payload = {
            "invoice_trans_id": item["invoice_trans_id"],
            "payment_trans_id": item["payment_trans_id"],
            "expected_invoice_remaining": item["invoice_remaining"],
            "expected_payment_remaining": item["payment_remaining"],
            "notes": "Comprovante 459 conferido",
        }
        url = f"/api/reconciliation/{job}/manual-match"
        for approval_source, confirmed in (("BATCH", True), ("SUGGESTION", False)):
            match = self.client.post(url, headers=self.headers, json={
                **payload, "approval_source": approval_source, "confirm_review": confirmed,
            })
            self.assertEqual(match.status_code, 409, match.text)
        self.assertEqual(self.get(job, "reconciled"), [])

        match = self.client.post(url, headers=self.headers, json={
            **payload, "approval_source": "SUGGESTION", "confirm_review": True,
        })
        self.assertEqual(match.status_code, 200, match.text)
        reconciled, = self.get(job, "reconciled")
        self.assertEqual(reconciled["match_notes"], payload["notes"])
        self.assertEqual(self.get(job, "suggestions?stage=5")["items"], [])

    def test_consolidated_origins_reprocess_and_are_deleted(self):
        from app.api.routes import UPLOAD_DIR

        october = source("10", "0,00", [["04/10/2026", "NOTA FISCAL 70001 FORNECEDOR", "", "90,00", "-90,00"]])
        november = source("11", "-90,00", [["05/11/2026", "PAGAMENTO OUTRO", "5,00", "", "-85,00"]])
        unrelated = november.replace(b"10.001.000/0001-00", b"99.999.999/0001-99")
        different_account = november.replace(b"2.1.30.100.000", b"2.1.30.100.001")
        first = ("files", ("outubro.csv", october, "text/csv"))
        for invalid in (unrelated, different_account, october):
            response = self.client.post(
                "/api/upload", headers=self.headers, files=[first, ("files", ("novembro.csv", invalid, "text/csv"))],
            )
            self.assertIn(response.status_code, (400, 409), response.text)
            self.assertEqual(list(UPLOAD_DIR.iterdir()), [])

        response = self.client.post(
            "/api/upload", headers=self.headers, files=[("files", ("novembro.csv", november, "text/csv")), first],
        )
        self.assertEqual(response.status_code, 200, response.text)
        job_id = response.json()["job_id"]
        self.assertEqual(self.get(job_id, "summary")["job"]["final_reported_balance"], "-85.00")
        summary = self.get(job_id, "summary?include_reconciled=true")["summary"]
        self.assertEqual(
            {item["filename"]: item["row_numbers"] for item in summary["composition_sources"].values()},
            {"outubro.csv": [6], "novembro.csv": [6]},
        )
        response = self.client.post(f"/api/reconciliation/{job_id}/reprocess", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        tab = self.client.get(f"/api/reconciliation/{job_id}/export/tab/dashboard", headers=self.headers)
        self.assertEqual(tab.status_code, 200, tab.text if tab.status_code != 200 else "")
        self.assertEqual(len(list(UPLOAD_DIR.iterdir())), 2)
        self.assertEqual(self.client.delete(f"/api/history/{job_id}", headers=self.headers).status_code, 200)
        self.assertEqual(list(UPLOAD_DIR.iterdir()), [])

    def test_branch_consolidation_never_matches_transactions_across_cnpjs(self):
        first = source("10", "0,00", [["01/10/2026", "NF 77711 FORNECEDOR BETA", "", "120,00", "-120,00"]])
        other = source("10", "0,00", [["02/10/2026", "PAGAMENTO NF 77711 FORNECEDOR BETA", "120,00", "", "120,00"]])
        other = other.replace(b"10.001.000/0001-00", b"10.001.000/0002-00")
        response = self.client.post(
            "/api/upload", headers=self.headers, data={"consolidation_mode": "branches"},
            files=[("files", ("primeira.csv", first, "text/csv")), ("files", ("outra.csv", other, "text/csv"))],
        )
        self.assertEqual(response.status_code, 200, response.text)
        job_id = response.json()["job_id"]
        summary = self.get(job_id, "summary?include_reconciled=true")
        self.assertEqual(summary["reconciled"], [])
        conn = get_connection()
        try:
            entities = {row["source_entity"] for row in conn.execute("SELECT source_entity FROM transactions WHERE job_id=?", (job_id,))}
        finally:
            conn.close()
        self.assertEqual(entities, {"10001000000100", "10001000000200"})

    def test_keeps_prior_approvals_and_reviews_opening_residual_after_next_month(self):
        october = source("10", "-50,00", [
            ["04/10/2026", "NF 55551 FORNECEDOR BETA", "", "100,00", "-150,00"],
            ["08/10/2026", "PAGAMENTO MENSAL SEM NUMERO", "30,00", "", "-120,00"],
            ["16/10/2026", "PAGAMENTO NF 42182 ALFA CONSULTORIA", "10,00", "", "-110,00"],
        ])
        response = self.upload("outubro.csv", october)
        self.assertEqual(response.status_code, 200, response.text)
        job = response.json()["job_id"]
        self.assertEqual(self.get(job, "summary?include_reconciled=true")["reconciled"], [])
        opening_file = "Data;Histórico;Valor\n14/09/2026;NF 42182 ALFA CONSULTORIA;50,00\n".encode("utf-8-sig")
        attached = self.client.post(f"/api/reconciliation/{job}/opening", headers=self.headers, files={
            "file": ("saldo-anterior.csv", opening_file, "text/csv"),
        })
        self.assertEqual(attached.status_code, 200, attached.text)
        previous = self.get(job, "divergences")
        invoice = self.get(job, "open")[0]
        payment = next(item for item in previous["unmapped_debits"] if Decimal(item["amount"]) == 30)
        matched = self.client.post(f"/api/reconciliation/{job}/manual-match", headers=self.headers, json={
            "invoice_trans_id": invoice["id"],
            "payment_trans_id": payment["id"],
            "expected_invoice_remaining": "100.00",
            "expected_payment_remaining": "30.00",
            "confirm_review": True,
        })
        self.assertEqual(matched.status_code, 200, matched.text)
        approved_before = self.get(job, "reconciled")
        self.assertEqual(self.get(job, "summary?include_reconciled=true")["reconciled"], approved_before)
        self.assertNotIn("reconciled", self.get(job, "summary"))
        opening = self.get(job, "opening-suggestions")
        suggestion = next(item for item in opening["items"] if Decimal(item["payment_amount"]) == 10)
        smart_match = self.client.post(f"/api/reconciliation/{job}/opening-approve", headers=self.headers, json={
            "opening_index": suggestion["opening_index"],
            "payment_trans_id": suggestion["payment_trans_id"],
            "opening_hash": suggestion["opening_hash"],
            "expected_opening": "50.00",
            "expected_payment": "10.00",
            "confirm_review": True,
        })
        self.assertEqual(smart_match.status_code, 200, smart_match.text)
        self.assertEqual(self.get(job, "divergences")["opening_pending"][0]["remaining_amount"], "40.00")
        sources = self.get(job, "summary?include_reconciled=true")["summary"]["composition_sources"]
        self.assertEqual(sources["OPENING:0"]["filename"], "saldo-anterior.csv")
        self.assertEqual(sources["OPENING:0"]["row_numbers"], [2])
        self.assertEqual(sources[suggestion["payment_trans_id"]]["row_numbers"], [8])

        november = source("11", "-110,00", [
            ["05/11/2026", "PAGAMENTO SEM REFERENCIA PARA REVISAO", "25,00", "", "-85,00"],
        ])
        forbidden = self.upload("novembro.csv", november, job, {"Authorization": "Bearer other"})
        self.assertEqual(forbidden.status_code, 403, forbidden.text)
        continued = self.upload("novembro.csv", november, job)
        self.assertEqual(continued.status_code, 200, continued.text)
        self.assertEqual(continued.json()["job_id"], job)
        repeated = self.upload("novembro.csv", november, job)
        self.assertEqual(repeated.status_code, 409, repeated.text)

        summary = self.get(job, "summary")
        self.assertEqual(summary["job"]["initial_balance"], "-50.00")
        self.assertEqual(summary["job"]["final_reported_balance"], "-85.00")
        self.assertEqual([m["month"] for m in summary["monthly_evolution"]], ["2026-10", "2026-11"])
        self.assertEqual(self.get(job, "open")[0]["remaining_amount"], "70.00")
        self.assertEqual(self.get(job, "reconciled"), approved_before)
        self.assertEqual(self.get(job, "summary?include_reconciled=true")["reconciled"], approved_before)
        pending = self.get(job, "divergences")
        previous_balance = pending["opening_pending"][0]
        self.assertEqual(previous_balance["remaining_amount"], "40.00")
        opening_ref = previous_balance["opening"]
        incoming = next(item for item in pending["unmapped_debits"] if Decimal(item["amount"]) == 25)
        payload = {
            "opening_index": opening_ref["index"],
            "payment_trans_id": incoming["id"],
            "opening_hash": opening_ref["hash"],
            "expected_opening": "40.00",
            "expected_payment": "25.00",
            "manual": True,
        }
        without_review = self.client.post(f"/api/reconciliation/{job}/opening-approve", headers=self.headers, json=payload)
        self.assertEqual(without_review.status_code, 422, without_review.text)
        with_review = self.client.post(f"/api/reconciliation/{job}/opening-approve", headers=self.headers, json={
            **payload, "confirm_review": True,
        })
        self.assertEqual(with_review.status_code, 200, with_review.text)
        result = self.get(job, "divergences")
        self.assertEqual(result["opening_pending"][0]["remaining_amount"], "15.00")
        self.assertFalse(result["unmapped_debits"])
        stale = self.client.post(f"/api/reconciliation/{job}/opening-approve", headers=self.headers, json={
            **payload, "confirm_review": True,
        })
        self.assertEqual(stale.status_code, 409, stale.text)

    def test_reprocess_keeps_all_periods_and_rejects_overlapping_ledger(self):
        october = source("10", "0,00", [
            ["04/10/2026", "NOTA FISCAL 70001 FORNECEDOR", "", "90,00", "-90,00"],
        ])
        response = self.upload("primeiro.csv", october)
        self.assertEqual(response.status_code, 200, response.text)
        job = response.json()["job_id"]
        overlap = source("10", "-90,00", [
            ["27/10/2026", "PAGAMENTO OUTRO", "5,00", "", "-85,00"],
        ])
        rejected = self.upload("overlap.csv", overlap, job)
        self.assertEqual(rejected.status_code, 409, rejected.text)
        self.assertEqual(self.get(job, "summary")["job"]["final_reported_balance"], "-90.00")

        november = source("11", "-90,00", [
            ["05/11/2026", "PAGAMENTO OUTRO", "5,00", "", "-85,00"],
        ])
        continued = self.upload("segundo.csv", november, job)
        self.assertEqual(continued.status_code, 200, continued.text)
        reprocessed = self.client.post(f"/api/reconciliation/{job}/reprocess", headers=self.headers)
        self.assertEqual(reprocessed.status_code, 200, reprocessed.text)
        summary = self.get(job, "summary?include_reconciled=true")
        self.assertEqual(Decimal(summary["job"]["final_reported_balance"]), Decimal("-85"))
        self.assertEqual([m["month"] for m in summary["monthly_evolution"]], ["2026-10", "2026-11"])
        self.assertEqual(
            {item["filename"]: item["row_numbers"] for item in summary["summary"]["composition_sources"].values()},
            {"primeiro.csv": [6], "segundo.csv": [6]},
        )

    def test_pdf_form_can_enable_and_disable_grouping(self):
        from reportlab.pdfgen import canvas

        buffer = io.BytesIO()
        pdf = canvas.Canvas(buffer)
        for i, line in enumerate((
            "Banco Bradesco",
            "Periodo: 01/11/2026 a 30/11/2026",
            "31/10/2026 SALDO ANTERIOR 100,00",
            "28/11/2026 PAGAMENTO CONTA TESTE -100,00",
        )):
            pdf.drawString(40, 800 - i * 16, line)
        pdf.save()

        ledger = source("11", "100,00", [
            ["01/11/2026", "PARCELA A", "", "13,00", "87,00"],
            ["03/11/2026", "PARCELA B", "", "19,00", "68,00"],
            ["07/11/2026", "PARCELA C", "", "28,00", "40,00"],
            ["17/11/2026", "PARCELA D", "", "40,00", "0,00"],
        ])
        files = {"statement_file": ("extrato.pdf", buffer.getvalue(), "application/pdf"),
                 "ledger_file": ("razao.csv", ledger, "text/csv")}
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                response = self.client.post("/api/bank/reconcile", headers=self.headers, files=files,
                                            data={"group_ledger_entries": str(enabled).lower()})
                self.assertEqual(response.status_code, 200, response.text)
                grouped = [m for m in response.json()["movements"] if m["matched_type"] == "AGRUPADO_N_1"]
                self.assertEqual(len(grouped), int(enabled))

    def test_groups_bank_amount_across_dates_only_once_when_enabled(self):
        statement = {"transactions": [
            {"trans_date": "30/11/2026", "amount": "-100.00"},
            {"trans_date": "01/12/2026", "amount": "-100.00"},
        ]}
        ledger = [
            {"id": str(index), "trans_date": f"0{index + 1}/11/2026", "history": f"Parcela {index + 1}",
             "trans_type": "CREDIT", "amount": str(amount)}
            for index, amount in enumerate((13, 19, 28, 40))
        ]
        ledger.append({"trans_type": "DEBIT", "trans_date": "30/11/2026", "history": "Direção oposta", "amount": "100"})
        enabled = run_bank_reconciliation(statement, ledger, Decimal(0), Decimal(0), group_ledger_entries=True)
        groups = [row for row in enabled["movements"] if row["matched_type"] == "AGRUPADO_N_1"]
        self.assertEqual(len(groups), 1)
        self.assertIn("4 lançamentos", groups[0]["notes"])
        self.assertIn("01/11/2026", groups[0]["notes"])
        self.assertNotIn("Direção oposta", groups[0]["notes"])

        disabled = run_bank_reconciliation(statement, ledger, Decimal(0), Decimal(0), group_ledger_entries=False)
        self.assertFalse(any(row["matched_type"] == "AGRUPADO_N_1" for row in disabled["movements"]))
