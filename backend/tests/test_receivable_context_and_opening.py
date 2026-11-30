"""
Test Contas a Receber (Ativo) contextual reconciliation and opening balance matching.
Validates the user's scenario:
- Opening balance has: SERVICOS PRESTADOS CONFORME NOTA FISCAL 42182 EMBRAER S.A. R$ 41.130,63 (Debit/Positive)
- Current period has: RECEBIMENTO NF 42182 EMBRAER S.A. R$ 41.130,63 (Credit)
- System detects RECEIVABLE context and properly matches them, clearing both to 0.
"""
import unittest
import uuid
import json
import sqlite3
import sys
from pathlib import Path
from decimal import Decimal

# Ensure backend root is on sys.path
backend_dir = Path(__file__).resolve().parent.parent
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from app.engine.context_detector import detect_accounting_context
from app.engine.extractor import extract_transaction_info
from app.engine.reconciler import run_reconciliation, v5_supplier_match
from app.engine.opening_matching_v5 import opening_candidates
from app.engine.opening_storage_v5 import (
    ensure_opening_storage,
    opening_state,
    opening_suggestions,
    register_opening_match
)
from app.engine.composition import composition


class TestReceivableContextAndOpening(unittest.TestCase):

    def test_receivable_context_detection(self):
        metadata = {
            "account_code": "1.1.2.01.000001",
            "company_name": "EMPRESA DE SERVICOS S.A.",
            "initial_balance": Decimal("41130.63"),
            "raw_initial_balance": "41.130,63 D"
        }
        transactions = [
            {
                "trans_type": "DEBIT",
                "history": "SERVICOS PRESTADOS CONFORME NOTA FISCAL 42208 CAIXA DE ASSISTENCIA",
                "amount": Decimal("54902.25")
            },
            {
                "trans_type": "CREDIT",
                "history": "RECEBIMENTO NF 42182 EMBRAER S.A.",
                "amount": Decimal("41130.63")
            }
        ]
        context = detect_accounting_context(metadata, transactions, "RAZAO CONTABIL CLIENTES A RECEBER")
        self.assertEqual(context["account_type"], "RECEIVABLE")
        self.assertEqual(context["account_nature"], "DEVEDORA")
        self.assertEqual(context["counterparty_label"], "Cliente")
        self.assertFalse(context["conflict_detected"])

    def test_embraer_opening_matching_and_settlement(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript("""
        CREATE TABLE jobs (
            id TEXT PRIMARY KEY,
            filename TEXT NOT NULL,
            file_path TEXT NOT NULL,
            created_at TEXT NOT NULL,
            company_name TEXT,
            cnpj TEXT,
            period TEXT,
            account_code TEXT,
            initial_balance TEXT DEFAULT '0.00',
            final_reported_balance TEXT DEFAULT '0.00',
            total_credits TEXT DEFAULT '0.00',
            total_debits TEXT DEFAULT '0.00',
            period_net_movement TEXT DEFAULT '0.00',
            status TEXT NOT NULL DEFAULT 'PENDING',
            account_type TEXT DEFAULT 'PAYABLE',
            math_validation_status TEXT DEFAULT 'VALID',
            math_explanation TEXT,
            metadata_json TEXT
        );

        CREATE TABLE transactions (
            id TEXT PRIMARY KEY,
            job_id TEXT NOT NULL,
            row_index INTEGER NOT NULL,
            trans_date TEXT NOT NULL,
            history TEXT NOT NULL,
            trans_type TEXT NOT NULL,
            amount TEXT NOT NULL,
            reported_balance TEXT,
            extracted_nf TEXT,
            extracted_supplier TEXT,
            cleaned_supplier TEXT,
            category TEXT,
            status TEXT NOT NULL DEFAULT 'EM_ABERTO',
            matched_amount TEXT DEFAULT '0.00',
            remaining_amount TEXT NOT NULL,
            is_reversal INTEGER DEFAULT 0,
            is_duplicate INTEGER DEFAULT 0
        );

        CREATE TABLE reconciliations (
            id TEXT PRIMARY KEY,
            job_id TEXT NOT NULL,
            match_type TEXT NOT NULL,
            invoice_trans_id TEXT,
            payment_trans_id TEXT,
            nf TEXT,
            supplier TEXT,
            invoice_amount TEXT,
            payment_amount TEXT,
            reconciled_amount TEXT NOT NULL,
            difference TEXT NOT NULL,
            confidence_score REAL NOT NULL,
            status TEXT NOT NULL,
            match_notes TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE opening_compositions (
            job_id TEXT PRIMARY KEY,
            payload TEXT NOT NULL
        );

        CREATE TABLE audit_logs (
            id TEXT PRIMARY KEY,
            job_id TEXT NOT NULL,
            action TEXT NOT NULL,
            details TEXT,
            timestamp TEXT NOT NULL
        );
        """)
        ensure_opening_storage(conn)

        job_id = "job-receivable-1"
        conn.execute("""
        INSERT INTO jobs (id, filename, file_path, created_at, company_name, initial_balance, final_reported_balance, account_type)
        VALUES (?, 'razao_clientes.xlsx', '/tmp/test.xlsx', '2026-10-01', 'EMPRESA TESTE', '41130.63', '0.00', 'RECEIVABLE')
        """, (job_id,))

        # Current month transactions: RECEBIMENTO NF 42182 (Credit of 41130.63)
        pay_id = "tx-pay-42182"
        ext = extract_transaction_info("RECEBIMENTO NF 42182 EMBRAER S.A.", "CREDIT")
        conn.execute("""
        INSERT INTO transactions (id, job_id, row_index, trans_date, history, trans_type, amount, extracted_nf, extracted_supplier, cleaned_supplier, remaining_amount)
        VALUES (?, ?, 1, '2026-10-05', 'RECEBIMENTO NF 42182 EMBRAER S.A.', 'CREDIT', '41130.63', ?, ?, ?, '41130.63')
        """, (pay_id, job_id, ext["extracted_nf"], ext["extracted_supplier"], ext["cleaned_supplier"]))

        # Opening composition: SERVICOS PRESTADOS CONFORME NOTA FISCAL 42182 EMBRAER S.A.
        # Positive in Contas a Receber (devedor)
        opening_payload = [
            {
                "trans_date": "2026-04-09",
                "extracted_nf": "42182",
                "extracted_supplier": "EMBRAER S.A.",
                "cleaned_supplier": "EMBRAER",
                "history": "SERVICOS PRESTADOS CONFORME NOTA FISCAL 42182 EMBRAER S.A.",
                "value": "41130.63"
            }
        ]
        conn.execute("""
        INSERT INTO opening_compositions (job_id, payload) VALUES (?, ?)
        """, (job_id, json.dumps(opening_payload))
        )

        # 1. Opening suggestions
        suggestions = opening_suggestions(conn, job_id)
        self.assertEqual(len(suggestions), 1)
        sug = suggestions[0]
        self.assertEqual(sug["opening_nf"], "42182")
        self.assertEqual(sug["payment_nf"], "42182")
        self.assertEqual(sug["category"], "EXATO")
        self.assertEqual(sug["score"], 100)
        self.assertTrue(sug["automatic_eligible"])

        # 2. Approve opening match
        register_opening_match(
            conn,
            job_id,
            opening_index=0,
            payment_id=pay_id,
            expected_hash=sug["opening_hash"],
            expected_opening="41130.63",
            expected_payment="41130.63"
        )

        # 3. Verify state after approval
        orig, rows, links = opening_state(conn, job_id)
        self.assertEqual(len(links), 1)
        self.assertEqual(rows[0]["status"], "QUITADO")
        self.assertEqual(Decimal(rows[0]["remaining_amount"]), Decimal("0.00"))

        pay_tx = dict(conn.execute("SELECT * FROM transactions WHERE id=?", (pay_id,)).fetchone())
        self.assertEqual(Decimal(pay_tx["remaining_amount"]), Decimal("0.00"))
        self.assertEqual(pay_tx["status"], "CONCILIADO")

        # 4. Verify composition using current_composition (same as API)
        from app.api.routes import current_composition
        job = dict(conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())
        comp = current_composition(conn, job)
        self.assertEqual(comp["difference"], "0.00")
        self.assertEqual(comp["opening_difference"], "0.00")
        self.assertTrue(comp["opening_complete"])
        
        # Ensure neither opening nor current invoice is displayed as open residual
        open_rows = [r for r in comp["rows"] if r["status"] == "EM ABERTO"]
        self.assertEqual(len(open_rows), 0)

        conn.close()


if __name__ == "__main__":
    unittest.main()
