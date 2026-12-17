from pydantic import StrictBool
# CONCILIA_V5_OPERATIONS_SECURITY_30A5B
"""
CONCILIA AI - FastAPI Application Routes
"""
import os
import re
import json
import uuid
import shutil
import sqlite3
from pathlib import Path
from datetime import datetime
from decimal import Decimal
from typing import List, Dict, Any, Optional, Tuple
from fastapi import APIRouter, UploadFile, File, Form, HTTPException, BackgroundTasks, Query, Header
from fastapi.responses import FileResponse, JSONResponse, Response

from app.config import UPLOAD_DIR, EXPORT_DIR, load_settings, save_settings
from app.database import get_connection
from app.engine.parser import parse_accounting_ledger
from app.engine.balance_validator import audit_accounting_balance
from app.engine.reconciler import run_reconciliation
from app.engine.exporter import export_reconciliation_excel, export_reconciliation_pdf
from app.schemas import AuditReportRequest, JobSummaryResponse, ManualMatchRequest

from app.engine.composition import composition, money


def lock_reconciliation_job(conn, job_id):
    if isinstance(conn, sqlite3.Connection):
        conn.execute("BEGIN IMMEDIATE")
        suffix = ""
    else:
        conn.execute("BEGIN")
        suffix = " FOR UPDATE"
    return conn.execute("SELECT * FROM jobs WHERE id=?" + suffix, (job_id,)).fetchone()


# CONCILIA_V5_PAYMENT_DETAILS
def payment_details(transactions, reconciliations):
    lookup = {t["id"]: t for t in transactions}
    details = []

    for r in reconciliations:
        if r.get("status") != "CONFIRMED":
            continue

        inv = lookup.get(r.get("invoice_trans_id"))
        pay = lookup.get(r.get("payment_trans_id"))

        if not inv or not pay:
            continue

        if inv["trans_type"] != "CREDIT" or pay["trans_type"] != "DEBIT":
            continue

        if inv.get("is_reversal") or pay.get("is_reversal"):
            continue

        residual = money(inv["remaining_amount"])

        details.append({
            "nf": inv.get("extracted_nf") or r.get("nf"),
            "supplier": inv.get("extracted_supplier"),
            "invoice_date": inv.get("trans_date"),
            "invoice_amount": str(money(inv["amount"])),
            "payment_date": pay.get("trans_date"),
            "payment_amount": str(money(pay["amount"])),
            "reconciled_amount": str(money(r["reconciled_amount"])),
            "matched_amount": str(money(inv["matched_amount"])),
            "remaining_amount": str(residual),
            "status": "PARCIAL" if residual > 0 else "QUITADO",
            "invoice_history": inv.get("history"),
            "payment_history": pay.get("history"),
            "invoice_row": inv.get("row_index"),
            "payment_row": pay.get("row_index"),
            "match_type": r.get("match_type"),
            "match_notes": r.get("match_notes"),
            "invoice_trans_id": inv["id"],
            "payment_trans_id": pay["id"],
            "reconciliation_id": r["id"]
        })

    return sorted(
        details,
        key=lambda r: (
            str(r["nf"] or ""),
            str(r["invoice_trans_id"]),
            str(r["payment_date"] or "")
        )
    )

# CONCILIA_V5_OPENING_INTEGRATION
def current_composition(conn, job):

    from app.engine.opening_storage_v5 import opening_state
    from app.engine.opening_matching_v5 import opening_audit

    job = dict(job)

    tx = [
        dict(r) for r in conn.execute(
            "SELECT * FROM transactions WHERE job_id=? ORDER BY row_index",
            (job["id"],)
        )
    ]

    original, opening_rows, links = opening_state(
        conn, job["id"]
    )

    reconciliations = [
        dict(r) for r in conn.execute(
            "SELECT * FROM reconciliations WHERE job_id=?",
            (job["id"],)
        )
    ]

    result = composition(job, tx, original)

    result["payment_details"] = payment_details(
        tx, reconciliations
    )

    result["opening_rows"] = opening_rows
    result["opening_matches_count"] = len(links)
    result["opening_matched_total"] = "0.00"

    if original is None:
        return result

    audit = opening_audit(
        job["initial_balance"], original
    )

    result["opening_difference"] = audit["unproven_balance"]
    result["opening_complete"] = audit["fully_documented"]
    result["opening_audit"] = audit

    result["rows"] = [
        r for r in result["rows"]
        if r["kind"] != "Saldo anterior detalhado"
    ]

    residual_rows = []

    for item in opening_rows:

        value = money(item["value"])
        matched = money(item["matched_amount"])

        if value == 0:
            continue

        acc_type = job.get("account_type", "PAYABLE")
        if matched > 0:
            orig_val = money(item["original"])
            residual_rows.append({
                "kind": (
                    "Saldo anterior - Baixa parcial (Débito)"
                    if acc_type == "RECEIVABLE"
                    else "Saldo anterior - Baixa parcial (Crédito)"
                ),
                "value": str(value),
                "date": item.get("trans_date", ""),
                "nf": item.get("extracted_nf", ""),
                "supplier": item.get("extracted_supplier", ""),
                "history": item.get("history", ""),
                "original": str(orig_val),
                "matched_amount": str(matched),
                "remaining_amount": str(abs(value)),
                "status": "PARCIALMENTE CONCILIADO",
                "transaction_id": (
                    "OPENING:" + str(item["opening_index"])
                ),
                "origin": "SALDO_ANTERIOR"
            })
        else:
            residual_rows.append({
                "kind": "Saldo anterior em aberto (sem baixa)",
                "value": str(value),
                "date": item.get("trans_date", ""),
                "nf": item.get("extracted_nf", ""),
                "supplier": item.get("extracted_supplier", ""),
                "history": item.get("history", ""),
                "original": item["original"],
                "matched_amount": item["matched_amount"],
                "remaining_amount": item["remaining_amount"],
                "status": item["status"],
                "transaction_id": (
                    "OPENING:" + str(item["opening_index"])
                ),
                "origin": "SALDO_ANTERIOR"
            })

    result["rows"] = residual_rows + result["rows"]

    lookup = {t["id"]: t for t in tx}

    for link in links:

        item = opening_rows[link["opening_index"]]
        pay = lookup.get(link["payment_trans_id"])

        if pay is None:
            raise ValueError(
                "Pagamento do saldo anterior nao localizado."
            )

        result["payment_details"].append({
            "nf": item.get("extracted_nf"),
            "supplier": item.get("extracted_supplier"),
            "invoice_date": item.get("trans_date"),
            "invoice_amount": item["original"],
            "payment_date": pay.get("trans_date"),
            "payment_amount": str(money(pay["amount"])),
            "reconciled_amount": link["amount"],
            "matched_amount": item["matched_amount"],
            "remaining_amount": item["remaining_amount"],
            "status": item["status"],
            "invoice_history": item.get("history"),
            "payment_history": pay.get("history"),
            "invoice_row": link["opening_index"] + 1,
            "payment_row": pay.get("row_index"),
            "match_type": "OPENING",
            "match_notes": link["reason"],
            "invoice_trans_id": (
                "OPENING:" + str(link["opening_index"])
            ),
            "payment_trans_id": pay["id"],
            "reconciliation_id": link["id"],
            "origin": "SALDO_ANTERIOR"
        })

    result["opening_matched_total"] = str(sum(
        (money(r["amount"]) for r in links),
        Decimal("0.00")
    ))

    total = sum(
        (money(r["value"]) for r in result["rows"]),
        Decimal("0.00")
    )

    reported = money(job["final_reported_balance"])

    result["total"] = str(total)
    result["reported"] = str(reported)
    result["difference"] = str(total - reported)
    result["valid"] = total == reported and bool(tx)

    return result



# CONCILIA_V5_LIVE_SUMMARY
def refresh_live_summary(conn, job_id, summary):
    from decimal import Decimal

    tx = [dict(r) for r in conn.execute(
        "SELECT * FROM transactions WHERE job_id=?",
        (job_id,)
    )]

    rec = [dict(r) for r in conn.execute(
        "SELECT * FROM reconciliations WHERE job_id=? AND status='CONFIRMED'",
        (job_id,)
    )]

    def dec(v):
        return Decimal(str(v or 0))

    credits = [t for t in tx if t["trans_type"] == "CREDIT"]
    debits = [t for t in tx if t["trans_type"] == "DEBIT"]

    opened = [t for t in credits if dec(t["remaining_amount"]) > 0]
    pending = [t for t in debits if dec(t["remaining_amount"]) > 0]

    total_credits = sum((dec(t["amount"]) for t in credits), Decimal(0))
    total_debits = sum((dec(t["amount"]) for t in debits), Decimal(0))

    total_matched = sum(
        (dec(t["matched_amount"]) for t in credits),
        Decimal(0)
    )

    total_open = sum(
        (dec(t["remaining_amount"]) for t in opened),
        Decimal(0)
    )

    total_pending = sum(
        (dec(t["remaining_amount"]) for t in pending),
        Decimal(0)
    )

    cents = [r for r in rec if r["match_type"] == "CENT_DIFFERENCE"]

    total_cents = sum(
        (dec(r["difference"]) for r in cents),
        Decimal(0)
    )

    summary.update({
        "total_transactions": len(tx),
        "total_invoices_count": len(credits),
        "total_payments_count": len(debits),
        "total_credits_value": str(total_credits),
        "total_debits_value": str(total_debits),
        "total_reconciled_value": str(total_matched),
        "reconciled_count": len([
            r for r in rec
            if r["match_type"] in ("EXACT_1_TO_1", "MANUAL")
        ]),
        "open_invoices_count": len(opened),
        "total_open_value": str(total_open),
        "unreconciled_payments_count": len(pending),
        "partial_count": len([
            t for t in tx if t["status"] == "PARCIAL"
        ]),
        "cent_differences_count": len(cents),
        "cent_differences_total": str(total_cents),
        "reconciliation_rate_pct": round(
            float(total_matched / total_credits * 100)
            if total_credits else 0, 2
        )
    })

    summary.setdefault("balance_composition", {}).update({
        "open_invoices_total": str(total_open),
        "open_invoices_count": len(opened),
        "unmapped_debits_total": str(total_pending),
        "unmapped_debits_count": len(pending),
        "cent_differences_total": str(total_cents),
        "cent_differences_count": len(cents)
    })


    # CONCILIA_V5_INDICATORS_23B
    from app.engine.opening_storage_v5 import opening_state

    zero = Decimal("0.00")

    def amount(t, field):
        return dec(t.get(field)).quantize(Decimal("0.01"))

    def total(items, field):
        return sum(
            (amount(t, field) for t in items),
            zero
        )

    def rate(numerator, denominator):
        if denominator <= zero:
            return 0.0
        return float(
            (numerator / denominator * 100).quantize(
                Decimal("0.01")
            )
        )

    def eligible(t):
        return (
            not t.get("is_duplicate")
            and not t.get("is_reversal")
            and t.get("status") not in ("DIFERENCA_CENTAVOS", "DIVERGENCIA_CENTAVOS")
            and amount(t, "amount") > zero
        )

    def settled(t):
        return (
            amount(t, "remaining_amount") == zero
            and amount(t, "matched_amount") == amount(t, "amount")
        )

    def partial(t):
        return (
            amount(t, "matched_amount") > zero
            and amount(t, "remaining_amount") > zero
        )

    valid_credits = [t for t in credits if eligible(t)]
    valid_debits = [t for t in debits if eligible(t)]

    settled_credits = [
        t for t in valid_credits if settled(t)
    ]

    partial_credits = [
        t for t in valid_credits if partial(t)
    ]

    partial_debits = [
        t for t in valid_debits if partial(t)
    ]

    untouched_credits = [
        t for t in valid_credits
        if amount(t, "matched_amount") == zero
        and amount(t, "remaining_amount") > zero
    ]

    original, opening_rows, opening_links = opening_state(
        conn, job_id
    )

    opening_credits = [
        t for t in opening_rows
        if amount(t, "value") < zero
        or (
            amount(t, "remaining_amount") == zero
            and amount(t, "matched_amount") > zero
        )
    ]

    opening_paid = sum(
        (dec(r["amount"]) for r in opening_links),
        zero
    )

    opening_original = total(
        opening_credits, "original"
    )

    opening_residual = total(
        opening_credits, "remaining_amount"
    )

    current_matched = total(
        valid_credits, "matched_amount"
    )

    current_original = total(
        valid_credits, "amount"
    )

    debit_matched = total(
        valid_debits, "matched_amount"
    )

    debit_original = total(
        valid_debits, "amount"
    )

    by_type = {}

    for item in rec:
        key = item.get("match_type") or "UNKNOWN"
        by_type[key] = by_type.get(key, 0) + 1

    undone_count = conn.execute(
        """
        SELECT COUNT(*)
        FROM audit_logs
        WHERE job_id=?
        AND action='UNDO_MATCH_V5'
        """,
        (job_id,)
    ).fetchone()[0]

    indicators = {
        "active_reconciliations_count": len(rec),
        "active_opening_matches_count": len(opening_links),
        "active_matches_total_count": (
            len(rec) + len(opening_links)
        ),
        "undone_count": undone_count,
        "reconciliations_by_type": by_type,

        "settled_invoices_count": len(settled_credits),
        "partial_invoices_count": len(partial_credits),
        "untouched_invoices_count": len(untouched_credits),
        "partial_payments_count": len(partial_debits),

        "current_credit_original": str(current_original),
        "current_credit_matched": str(current_matched),
        "current_credit_residual": str(total(valid_credits, "remaining_amount")),
        "current_debit_original": str(debit_original),
        "current_debit_matched": str(debit_matched),
        "current_debit_residual": str(total(valid_debits, "remaining_amount")),

        "current_credit_rate_pct": rate(
            current_matched, current_original
        ),
        "current_debit_rate_pct": rate(
            debit_matched, debit_original
        ),

        "opening_attached": original is not None,
        "opening_credit_original": str(opening_original),
        "opening_credit_matched": str(opening_paid),
        "opening_credit_residual": str(opening_residual),

        "opening_settled_count": len([
            t for t in opening_credits if (amount(t, "remaining_amount") == zero and amount(t, "matched_amount") == amount(t, "original") and amount(t, "original") > zero)
        ]),
        "opening_partial_count": len([
            t for t in opening_credits if partial(t)
        ]),
        "opening_rate_pct": rate(
            opening_paid, opening_original
        ),

        "combined_credit_original": str(
            current_original + opening_original
        ),
        "combined_credit_matched": str(
            current_matched + opening_paid
        ),
        "combined_credit_rate_pct": rate(
            current_matched + opening_paid,
            current_original + opening_original
        )
    }

    # CONCILIA_V5_INDICATORS_25A
    summary["indicators_v5"] = indicators

    return summary


router = APIRouter(prefix="/api")

@router.get("/health")
def health():
    return {"status": "ok", "app": "CONCILIA AI", "version": "1.0.0"}

@router.get("/settings")
def get_system_settings():
    return load_settings()

@router.post("/settings")
def update_system_settings(payload: Dict[str, Any]):

    try:

        updated = save_settings(payload)

    except ValueError as exc:

        raise HTTPException(
            422,
            str(exc)
        ) from exc

    except Exception as exc:

        raise HTTPException(
            500,
            "Nao foi possivel salvar as configuracoes."
        ) from exc

    return {
        "success": True,
        "settings": updated
    }

@router.post("/reconciliation/{job_id}/reprocess")
def reprocess_job(job_id: str, authorization: Optional[str] = Header(None)):
    # CONCILIA_V5_REPROCESS_SAFETY_30A4
    from decimal import Decimal
    import logging
    from app.auth import get_current_user, assert_job_owner
    current_user = get_current_user(authorization)

    conn = get_connection()
    try:
        assert_job_owner(conn, job_id, current_user)
        job_row = lock_reconciliation_job(conn, job_id)
        if not job_row:
            raise HTTPException(status_code=404, detail="Job não encontrado.")
        job_data = dict(job_row)


        if conn.execute(
            "SELECT 1 FROM opening_matches_v5 WHERE job_id=? LIMIT 1",
            (job_id,)
        ).fetchone():
            raise HTTPException(
                409,
                "Reprocessamento bloqueado: existem baixas "
                "registradas do saldo anterior."
            )

        if conn.execute(
            "SELECT 1 FROM reconciliations WHERE job_id=? "
            "AND match_type='MANUAL' AND status='CONFIRMED' LIMIT 1",
            (job_id,)
        ).fetchone():
            raise HTTPException(
                409,
                "Reprocessamento bloqueado: existem "
                "conciliacoes manuais aprovadas."
            )
        if conn.execute(
            "SELECT 1 FROM audit_logs WHERE job_id=? "
            "AND action='UNDO_MATCH_V5' LIMIT 1",
            (job_id,)
        ).fetchone():
            raise HTTPException(
                409,
                "Reprocessamento bloqueado: existem "
                "conciliacoes desfeitas pelo usuario."
            )


        file_path = str(UPLOAD_DIR / os.path.basename(job_data["file_path"]))
        if not os.path.exists(file_path):
            raise HTTPException(status_code=400, detail="Arquivo original não encontrado no servidor.")

        import hashlib
        from pathlib import Path

        source_hash_before = hashlib.sha256(
            Path(file_path).read_bytes()
        ).hexdigest()

        stored_metadata = json.loads(
            job_data.get("metadata_json") or "{}"
        )

        import_config = stored_metadata.get(
            "import_mapping_v5"
        )

        if import_config:
            from pathlib import Path

            digest = hashlib.sha256(
                Path(file_path).read_bytes()
            ).hexdigest()

            if digest != import_config["file_hash"]:

                raise HTTPException(
                    409,
                    "Arquivo original alterado. "
                    "Reprocessamento bloqueado."
                )

            parse_result = parse_accounting_ledger(
                file_path,
                header_row=import_config["header_row"],
                column_mapping=import_config["mapping"],
            )
        else:
            parse_result = parse_accounting_ledger(file_path)
        source_hash_after = hashlib.sha256(
            Path(file_path).read_bytes()
        ).hexdigest()

        if source_hash_before != source_hash_after:
            raise HTTPException(
                409,
                "Arquivo alterado durante a leitura."
            )

        metadata = parse_result["metadata"]
        raw_transactions = list(parse_result["transactions"])
        for source in stored_metadata.get("continuation_sources", []):
            continuation_path = UPLOAD_DIR / Path(source["file_path"]).name
            if not continuation_path.is_file() or hashlib.sha256(continuation_path.read_bytes()).hexdigest() != source["file_hash"]:
                raise HTTPException(409, "Um Razão anexado não está disponível ou foi alterado.")
            mapping = source.get("mapping") or {}
            parsed = parse_accounting_ledger(
                str(continuation_path),
                header_row=mapping.get("header_row"),
                column_mapping=mapping.get("mapping"),
            )
            if hashlib.sha256(continuation_path.read_bytes()).hexdigest() != source["file_hash"]:
                raise HTTPException(409, "Um Razão anexado foi alterado durante a leitura.")
            raw_transactions.extend(
                dict(row, row_index=source["row_offset"] + i)
                for i, row in enumerate(parsed["transactions"])
            )
            metadata["final_reported_balance"] = money(source["final_balance"])
            metadata["period"] = job_data["period"]

        math_audit = audit_accounting_balance(
            metadata["initial_balance"],
            metadata["final_reported_balance"],
            raw_transactions
        )

        if math_audit["status"] != "VALID":
            raise HTTPException(
                422,
                "Reprocessamento com validacao invalida."
            )


        from app.engine.manual_safety_v5 import strict_money_v5

        if not raw_transactions:
            raise HTTPException(
                422,
                "Nenhum lancamento reconhecido."
            )

        for field in (
            "initial_balance",
            "final_reported_balance",
        ):
            if strict_money_v5(metadata[field]) != strict_money_v5(
                job_data[field]
            ):
                raise HTTPException(
                    409,
                    "Os saldos contabeis do arquivo diferem "
                    "do documento original. Importe como novo documento."
                )

        source_debits = sum(
            (
                strict_money_v5(t["amount"])
                for t in raw_transactions
                if t["trans_type"] == "DEBIT"
            ),
            Decimal("0.00")
        )

        source_credits = sum(
            (
                strict_money_v5(t["amount"])
                for t in raw_transactions
                if t["trans_type"] == "CREDIT"
            ),
            Decimal("0.00")
        )

        if (
            source_debits != strict_money_v5(job_data["total_debits"])
            or source_credits != strict_money_v5(job_data["total_credits"])
        ):
            raise HTTPException(
                409,
                "Os movimentos contabeis diferem do documento original."
            )

        if (
            strict_money_v5(metadata["initial_balance"])
            + source_debits
            - source_credits
            != strict_money_v5(metadata["final_reported_balance"])
        ):
            raise HTTPException(
                422,
                "A equacao contabil nao fecha."
            )


        def ledger_identity(t):
            balance = t.get("reported_balance")

            return (
                int(t["row_index"]),
                str(t["trans_date"]),
                str(t["history"]),
                str(t["trans_type"]),
                strict_money_v5(t["amount"]),
                (
                    strict_money_v5(balance)
                    if balance is not None and balance != ""
                    else None
                ),
            )

        previous_transactions = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM transactions WHERE job_id=?",
                (job_id,)
            )
        ]

        previous_identity = sorted(
            (ledger_identity(t) for t in previous_transactions),
            key=lambda item: item[0]
        )

        new_identity = sorted(
            (ledger_identity(t) for t in raw_transactions),
            key=lambda item: item[0]
        )

        if previous_identity != new_identity:
            raise HTTPException(
                409,
                "Os lancamentos originais foram alterados ou "
                "interpretados de forma diferente. "
                "Importe o arquivo como novo documento."
            )

        reconcile_result = run_reconciliation(job_id, raw_transactions, account_type=job_data.get("account_type", "PAYABLE"))
        transactions = reconcile_result["transactions"]
        reconciliations = reconcile_result["reconciliations"]
        summary = reconcile_result["summary"]


        from app.engine.manual_safety_v5 import (
            validate_manual_composition_v5,
            validate_manual_transition_v5,
        )

        before_composition = current_composition(
            conn, job_data
        )

        validate_manual_composition_v5(
            before_composition
        )

        if not transactions:
            raise HTTPException(
                422,
                "O motor retornou uma lista vazia."
            )

        if len(transactions) != len(raw_transactions):
            raise HTTPException(
                409,
                "Quantidade de lancamentos alterada pelo motor."
            )

        if sorted(
            (ledger_identity(t) for t in transactions),
            key=lambda item: item[0]
        ) != new_identity:
            raise HTTPException(
                409,
                "O motor alterou os lancamentos originais."
            )

        conn.execute("DELETE FROM reconciliations WHERE job_id = ?", (job_id,))
        conn.execute("DELETE FROM transactions WHERE job_id = ?", (job_id,))

        conn.execute("""
        UPDATE jobs SET
            total_credits = ?, total_debits = ?, period_net_movement = ?,
            math_validation_status = ?, math_explanation = ?, metadata_json = ?
        WHERE id = ?
        """, (
            str(summary["total_credits_value"]),
            str(summary["total_debits_value"]),
            str(summary["period_net_movement"]),
            math_audit["status"],
            json.dumps(math_audit, ensure_ascii=False),
            json.dumps(
                {
                    **stored_metadata,
                    "summary": summary,
                },
                ensure_ascii=False
            ),
            job_id
        ))

        for t in transactions:
            conn.execute("""
            INSERT INTO transactions (
                id, job_id, row_index, trans_date, history, trans_type, amount,
                reported_balance, extracted_nf, extracted_supplier, cleaned_supplier,
                category, status, matched_amount, remaining_amount, is_reversal, is_duplicate
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                t["id"], job_id, t["row_index"], t["trans_date"], t["history"],
                t["trans_type"], str(t["amount"]),
                str(t["reported_balance"]) if t["reported_balance"] is not None else None,
                t["extracted_nf"], t["extracted_supplier"], t["cleaned_supplier"],
                t["category"], t["status"], str(t["matched_amount"]),
                str(t["remaining_amount"]), t["is_reversal"], t["is_duplicate"]
            ))

        for r in reconciliations:
            conn.execute("""
            INSERT INTO reconciliations (
                id, job_id, match_type, invoice_trans_id, payment_trans_id, nf,
                supplier, invoice_amount, payment_amount, reconciled_amount, difference,
                confidence_score, status, match_notes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                r["id"], job_id, r["match_type"], r["invoice_trans_id"],
                r["payment_trans_id"], r["nf"], r["supplier"],
                r["invoice_amount"], r["payment_amount"], r["reconciled_amount"],
                r["difference"], r["confidence_score"], r["status"],
                r["match_notes"], r["created_at"]
            ))

        conn.execute("""
        INSERT INTO audit_logs (id, job_id, action, details, timestamp)
        VALUES (?, ?, ?, ?, ?)
        """, (
            str(uuid.uuid4()), job_id, "REPROCESS_WITH_SETTINGS",
            f"Reprocessado com novas configurações. {len(transactions)} lançamentos e {len(reconciliations)} conciliações.",
            datetime.now().isoformat()
        ))

        updated_job = conn.execute(
            "SELECT * FROM jobs WHERE id=?",
            (job_id,)
        ).fetchone()

        if not updated_job:
            raise RuntimeError(
                "Documento ausente apos reprocessamento."
            )

        after_composition = current_composition(
            conn, dict(updated_job)
        )

        validate_manual_composition_v5(
            after_composition
        )

        validate_manual_transition_v5(
            before_composition,
            after_composition
        )

        if strict_money_v5(
            after_composition["total"]
        ) != strict_money_v5(
            job_data["final_reported_balance"]
        ):
            raise HTTPException(
                409,
                "Composicao final diferente do saldo contabil."
            )

        if conn.execute(
            "PRAGMA foreign_key_check"
        ).fetchone():
            raise RuntimeError(
                "Falha de integridade referencial."
            )

        if hashlib.sha256(
            Path(file_path).read_bytes()
        ).hexdigest() != source_hash_before:
            raise HTTPException(
                409,
                "Arquivo alterado durante o reprocessamento."
            )

        conn.commit()

        return {"success": True, "summary": summary, "math_audit": math_audit}
    except HTTPException:
        conn.rollback()
        raise

    except ValueError as exc:
        conn.rollback()
        raise HTTPException(
            409,
            str(exc)
        ) from exc

    except Exception as exc:
        conn.rollback()

        logging.getLogger(__name__).exception(
            "Falha no reprocessamento do documento %s",
            job_id
        )

        raise HTTPException(
            500,
            "Reprocessamento interrompido. "
            "Nenhuma alteracao foi confirmada."
        ) from exc

    finally:
        conn.close()

@router.post("/upload")
async def upload_and_process_ledger(
    file: Optional[UploadFile] = File(None),
    files: Optional[List[UploadFile]] = File(None),
    header_row: Optional[int] = Form(None),
    column_mapping: Optional[str] = Form(None),
    mapping_fingerprint: Optional[str] = Form(None),
    continue_job_id: Optional[str] = Form(None),
    authorization: Optional[str] = Header(None),
):
    """
    Receives one or more accounting ledgers (.xls, .xlsx, .csv), parses transactions,
    performs mathematical audit, and runs automatic reconciliation.
    Supports multi-file consolidation (e.g. 2 months or 2 branches together).
    """
    # CONCILIA_V5_IMPORT_CONFIRM_29D32
    from app.auth import get_current_user, assert_job_owner
    auth_user = get_current_user(authorization)

    from app.operations_security_v5 import validate_uploaded_file_v5
    import hashlib
    import re
    from pathlib import Path

    from app.engine.import_preview_v5 import (
        validate_upload_v5,
        ALLOWED_EXTENSIONS,
        MAX_BYTES,
    )

    upload_list: List[UploadFile] = []
    if files:
        upload_list.extend([f for f in files if f and f.filename])
    if not upload_list and file and file.filename:
        upload_list.append(file)

    if not upload_list:
        raise HTTPException(400, "Nenhum arquivo enviado.")

    if continue_job_id and len(upload_list) != 1:
        raise HTTPException(400, "Envie um Razão por vez para continuar a conciliação.")

    for f in upload_list:
        validate_uploaded_file_v5(f)

    if len(upload_list) > 1:
        unique_uploads: List[UploadFile] = []
        seen_hashes = set()
        for f in upload_list:
            f.file.seek(0)
            file_digest = hashlib.sha256(f.file.read()).hexdigest()
            f.file.seek(0)
            if file_digest not in seen_hashes:
                seen_hashes.add(file_digest)
                unique_uploads.append(f)
        upload_list = unique_uploads

    job_id = str(uuid.uuid4())
    mapped = any(
        value is not None
        for value in (
            header_row,
            column_mapping,
            mapping_fingerprint,
        )
    )

    import_config = None
    conn = None
    committed = False
    saved_path = None

    mapping = None
    if mapped:
        if (
            header_row is None
            or not column_mapping
            or not mapping_fingerprint
        ):
            raise HTTPException(
                400,
                "Mapeamento ou confirmacao incompleta."
            )

        try:
            mapping = json.loads(column_mapping)
            if not isinstance(mapping, dict):
                raise ValueError("Mapeamento invalido.")

            upload_list[0].file.seek(0)
            validation = validate_upload_v5(
                upload_list[0], header_row, mapping
            )
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                400,
                "Mapeamento invalido: " + str(exc)
            ) from exc

        if not validation["valid"]:
            raise HTTPException(
                422,
                "Validacao contabil nao aprovada."
            )

        if validation["mapping_fingerprint"] != mapping_fingerprint:
            raise HTTPException(
                409,
                "Arquivo ou mapeamento alterado. Valide novamente."
            )

        import_config = {
            "header_row": header_row,
            "mapping": mapping,
            "file_hash": validation["file_hash"],
            "mapping_fingerprint": mapping_fingerprint,
        }

    try:
        if len(upload_list) == 1:
            single_f = upload_list[0]
            filename = Path((single_f.filename or "ledger.xls").replace("\\\\", "/")).name
            suffix = Path(filename).suffix.lower()
            if suffix not in ALLOWED_EXTENSIONS:
                raise HTTPException(400, "Formato de planilha nao suportado.")

            safe_name = re.sub(r'[^A-Za-z0-9_.-]', '_', filename)[:120]
            saved_path = UPLOAD_DIR / f"{job_id}_{safe_name}{suffix}"

            single_f.file.seek(0)
            digest = hashlib.sha256()
            total = 0

            with saved_path.open("xb") as buffer:
                while True:
                    chunk = single_f.file.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_BYTES:
                        raise HTTPException(413, "Planilha acima de 50 MB.")
                    digest.update(chunk)
                    buffer.write(chunk)

            if not total:
                raise HTTPException(400, "Planilha vazia.")

            file_hash = digest.hexdigest()
            if mapped:
                if file_hash != import_config["file_hash"]:
                    raise HTTPException(409, "Arquivo alterado.")
                parse_result = parse_accounting_ledger(
                    str(saved_path),
                    header_row=header_row,
                    column_mapping=mapping,
                )
            else:
                parse_result = parse_accounting_ledger(str(saved_path))

            metadata = parse_result["metadata"]
            raw_transactions = parse_result["transactions"]
        else:
            # Multi-file upload consolidation
            parsed_ledgers = []
            file_names = []
            for idx, mf in enumerate(upload_list):
                mf_name = Path((mf.filename or f"ledger_{idx}.xls").replace("\\\\", "/")).name
                mf_suffix = Path(mf_name).suffix.lower()
                if mf_suffix not in ALLOWED_EXTENSIONS:
                    raise HTTPException(400, f"Formato de '{mf_name}' nao suportado.")
                mf_safe = re.sub(r'[^A-Za-z0-9_.-]', '_', mf_name)[:60]
                file_names.append(mf_name)
                mf_saved_path = UPLOAD_DIR / f"{job_id}_{idx}_{mf_safe}{mf_suffix}"

                mf.file.seek(0)
                mf_total = 0
                with mf_saved_path.open("xb") as buffer:
                    while True:
                        chunk = mf.file.read(1024 * 1024)
                        if not chunk:
                            break
                        mf_total += len(chunk)
                        if mf_total > MAX_BYTES:
                            raise HTTPException(413, f"Planilha '{mf_name}' acima de 50 MB.")
                        buffer.write(chunk)

                if not mf_total:
                    raise HTTPException(400, f"Planilha '{mf_name}' esta vazia.")

                if mapped and mapping:
                    pres = parse_accounting_ledger(
                        str(mf_saved_path),
                        header_row=header_row,
                        column_mapping=mapping,
                    )
                else:
                    pres = parse_accounting_ledger(str(mf_saved_path))
                parsed_ledgers.append(pres)

            # Consolidate transactions
            all_raw_transactions = []
            row_count = 0
            total_credits = Decimal('0.00')
            total_debits = Decimal('0.00')

            for pres in parsed_ledgers:
                for t in pres["transactions"]:
                    t_copy = dict(t)
                    t_copy["id"] = str(uuid.uuid4())
                    t_copy["row_index"] = row_count
                    row_count += 1
                    all_raw_transactions.append(t_copy)
                    if t["trans_type"] == "CREDIT":
                        total_credits += Decimal(str(t["amount"]))
                    else:
                        total_debits += Decimal(str(t["amount"]))

            first_meta = parsed_ledgers[0]["metadata"]
            last_meta = parsed_ledgers[-1]["metadata"]
            first_initial = Decimal(str(first_meta.get("initial_balance") or "0.00"))
            last_final = Decimal(str(last_meta.get("final_reported_balance") or "0.00"))

            sum_initials = sum(Decimal(str(p["metadata"].get("initial_balance") or "0.00")) for p in parsed_ledgers)
            sum_finals = sum(Decimal(str(p["metadata"].get("final_reported_balance") or "0.00")) for p in parsed_ledgers)

            if abs(first_initial + total_credits - total_debits - last_final) <= Decimal('0.05'):
                comb_initial = first_initial
                comb_final = last_final
            elif abs(sum_initials + total_credits - total_debits - sum_finals) <= Decimal('0.05'):
                comb_initial = sum_initials
                comb_final = sum_finals
            else:
                comb_initial = first_initial
                comb_final = first_initial + total_credits - total_debits

            periods = [str(p["metadata"].get("period") or "").strip() for p in parsed_ledgers if p["metadata"].get("period")]
            combined_period = " + ".join(dict.fromkeys(periods)) if periods else (first_meta.get("period") or "")

            metadata = {
                "company_name": first_meta.get("company_name") or "CONSOLIDAÇÃO MULTI-PLANILHAS",
                "cnpj": first_meta.get("cnpj") or "",
                "period": combined_period,
                "account_code": first_meta.get("account_code") or "",
                "initial_balance": comb_initial,
                "final_reported_balance": comb_final,
                "total_credits": total_credits,
                "total_debits": total_debits,
                "period_net_movement": total_credits - total_debits,
            }
            raw_transactions = all_raw_transactions
            filename = f"Consolidado ({len(upload_list)} arquivos): " + ", ".join(file_names)[:100]
            saved_path = UPLOAD_DIR / f"{job_id}_consolidado.xls"
        
        # 2. Mathematical Audit
        math_audit = audit_accounting_balance(
            metadata["initial_balance"],
            metadata["final_reported_balance"],
            raw_transactions
        )
        
        if mapped and math_audit["status"] != "VALID":
            raise HTTPException(
                422,
                "A auditoria contabil final nao foi aprovada."
            )

        continuation = None
        if continue_job_id:
            from app.engine.ledger_continuation import build_continuation

            conn = get_connection()
            assert_job_owner(conn, continue_job_id, auth_user)
            previous = lock_reconciliation_job(conn, continue_job_id)
            if previous is None:
                raise HTTPException(404, "Conciliação em aberto não encontrada.")
            previous = dict(previous)
            stored = json.loads(previous.get("metadata_json") or "{}")
            sources = stored.setdefault("continuation_sources", [])
            if any(source["file_hash"] == file_hash for source in sources):
                raise HTTPException(409, "Este Razão já foi anexado à conciliação.")
            existing = [dict(row) for row in conn.execute(
                "SELECT * FROM transactions WHERE job_id=?", (continue_job_id,)
            )]
            try:
                raw_transactions, final, period, math_audit, offset = build_continuation(
                    previous, existing, metadata, raw_transactions
                )
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            sources.append({
                "filename": filename,
                "file_path": saved_path.name,
                "file_hash": file_hash,
                "mapping": import_config,
                "row_offset": offset,
                "final_balance": str(final),
            })
            continuation = (previous, stored, final, period)
            job_id = continue_job_id

        # 3. Reconciliation Engine
        acc_type = (continuation[0] if continuation else metadata).get("account_type") or "PAYABLE"
        reconcile_result = run_reconciliation(job_id, raw_transactions, account_type=acc_type)
        transactions = reconcile_result["transactions"]
        reconciliations = reconcile_result["reconciliations"]
        summary = reconcile_result["summary"]
        
        # 4. Save into Database
        from datetime import timedelta as _td
        user_id = auth_user["id"]
        now_utc_dt = _utc_now()
        job_expires_iso = _fmt_utc_iso(now_utc_dt + _td(days=DEFAULT_BALANCE_SHEET_MAP_TTL_DAYS))

        def _trunc(val, max_len: int):
            if val is None:
                return None
            s = str(val)
            return s[:max_len] if len(s) > max_len else s

        if conn is None:
            conn = get_connection()
        with conn:
            if continuation:
                previous, stored, final, period = continuation
                credits = money(math_audit["total_credits"])
                debits = money(math_audit["total_debits"])
                old_expiration = previous.get("expires_at") or ""
                conn.execute("""
                    UPDATE jobs
                    SET period=?, final_reported_balance=?, total_credits=?,
                        total_debits=?, period_net_movement=?, math_validation_status=?,
                        math_explanation=?, metadata_json=?, expires_at=?
                    WHERE id=?
                """, (
                    period, str(final), str(credits), str(debits), str(credits - debits),
                    math_audit["status"], json.dumps(math_audit, ensure_ascii=False),
                    json.dumps(stored, ensure_ascii=False), max(old_expiration, job_expires_iso), job_id,
                ))
            else:
                conn.execute("""
                INSERT INTO jobs (
                    id, filename, file_path, created_at, company_name, cnpj, period, account_code,
                    initial_balance, final_reported_balance, total_credits, total_debits,
                    period_net_movement, status, account_type, math_validation_status, math_explanation, metadata_json, user_id,
                    expires_at, extensions_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    job_id,
                    _trunc(filename, 255),
                    str(saved_path),
                    datetime.now().isoformat(),
                    _trunc(metadata["company_name"], 255),
                    _trunc(metadata["cnpj"], 50),
                    _trunc(metadata["period"], 100),
                    _trunc(metadata["account_code"], 100),
                    str(metadata["initial_balance"]),
                    str(metadata["final_reported_balance"]),
                    str(summary["total_credits_value"]),
                    str(summary["total_debits_value"]),
                    str(summary["period_net_movement"]),
                    "PROCESSED",
                    acc_type,
                    math_audit["status"],
                    json.dumps(math_audit, ensure_ascii=False),
                    json.dumps(
                        {
                            "summary": summary,
                            "import_mapping_v5": import_config,
                            "context_info": metadata.get("context_info"),
                        },
                        ensure_ascii=False
                    ),
                    user_id,
                    job_expires_iso,
                    0
                ))
            
            for t in transactions:
                conn.execute("""
                INSERT INTO transactions (
                    id, job_id, row_index, trans_date, history, trans_type, amount,
                    reported_balance, extracted_nf, extracted_supplier, cleaned_supplier,
                    category, status, matched_amount, remaining_amount, is_reversal, is_duplicate
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    t["id"],
                    job_id,
                    t["row_index"],
                    _trunc(t["trans_date"], 50),
                    t["history"],
                    _trunc(t["trans_type"], 50),
                    str(t["amount"]),
                    str(t["reported_balance"]) if t["reported_balance"] is not None else None,
                    _trunc(t["extracted_nf"], 100),
                    _trunc(t["extracted_supplier"], 255),
                    _trunc(t["cleaned_supplier"], 255),
                    _trunc(t["category"], 100),
                    _trunc(t["status"], 50),
                    str(t["matched_amount"]),
                    str(t["remaining_amount"]),
                    t["is_reversal"],
                    t["is_duplicate"]
                ))
                
            for r in reconciliations:
                conn.execute("""
                INSERT INTO reconciliations (
                    id, job_id, match_type, invoice_trans_id, payment_trans_id, nf,
                    supplier, invoice_amount, payment_amount, reconciled_amount, difference,
                    confidence_score, status, match_notes, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    r["id"],
                    job_id,
                    _trunc(r["match_type"], 50),
                    r["invoice_trans_id"],
                    r["payment_trans_id"],
                    _trunc(r["nf"], 100),
                    _trunc(r["supplier"], 255),
                    r["invoice_amount"],
                    r["payment_amount"],
                    r["reconciled_amount"],
                    r["difference"],
                    r["confidence_score"],
                    _trunc(r["status"], 50),
                    r["match_notes"],
                    r["created_at"]
                ))
                
            conn.execute("""
            INSERT INTO audit_logs (id, job_id, action, details, timestamp)
            VALUES (?, ?, ?, ?, ?)
            """, (
                str(uuid.uuid4()),
                job_id,
                "CONTINUATION_IMPORT" if continuation else "INITIAL_PROCESSING",
                (f"Razão anexado ({filename}). " if continuation else "")
                + f"Processados {len(transactions)} lançamentos e {len(reconciliations)} conciliações.",
                datetime.now().isoformat()
            ))
        committed = True
        conn.close()
        conn = None
        
        return {
            "success": True,
            "job_id": job_id,
            "message": "Razão anexado à conciliação em aberto." if continuation
            else "Arquivo contábil processado e conciliado com sucesso!",
            "summary": summary,
            "math_audit": math_audit
        }
        
    except HTTPException:
        raise

    except ValueError as exc:
        raise HTTPException(
            400, str(exc)
        ) from exc

    except Exception as exc:
        import traceback
        traceback.print_exc()

        raise HTTPException(
            500,
            "Nao foi possivel processar o documento."
        ) from exc

    finally:
        if conn is not None:
            try:
                if not committed:
                    conn.rollback()
            finally:
                conn.close()

        if not committed and saved_path is not None:
            saved_path.unlink(missing_ok=True)

def _enrich_retention_fields(row_dict: Dict[str, Any], now_dt: datetime) -> Dict[str, Any]:
    from datetime import timedelta as _td
    exp_raw = row_dict.get("expires_at") or ""
    if exp_raw:
        exp_dt = _parse_utc_iso(exp_raw)
    else:
        exp_dt = now_dt + _td(days=DEFAULT_BALANCE_SHEET_MAP_TTL_DAYS)
        exp_raw = _fmt_utc_iso(exp_dt)
    rem_sec = max(0.0, (exp_dt - now_dt).total_seconds())
    row_dict["expires_at"] = exp_raw
    row_dict["extensions_count"] = int(row_dict.get("extensions_count") or 0)
    row_dict["hours_remaining"] = round(rem_sec / 3600.0, 1)
    row_dict["days_remaining"] = int(rem_sec // 86400)
    return row_dict


@router.get("/jobs")
def list_jobs(authorization: Optional[str] = Header(None)):
    from app.auth import get_current_user
    from datetime import timedelta as _td
    user = get_current_user(authorization)
    now_dt = _utc_now()
    now_iso = _fmt_utc_iso(now_dt)
    default_exp_iso = _fmt_utc_iso(now_dt + _td(days=DEFAULT_BALANCE_SHEET_MAP_TTL_DAYS))
    conn = get_connection()
    try:
        try:
            # Fast read-only check before issuing any write lock on MySQL
            has_null = conn.execute(
                "SELECT 1 FROM jobs WHERE expires_at IS NULL OR expires_at = '' LIMIT 1"
            ).fetchone()
            if has_null:
                with conn:
                    conn.execute(
                        "UPDATE jobs SET expires_at = ? WHERE (expires_at IS NULL OR expires_at = '')",
                        (default_exp_iso,),
                    )
            has_expired = conn.execute(
                "SELECT 1 FROM jobs WHERE expires_at IS NOT NULL AND expires_at <> '' AND expires_at <= ? LIMIT 1",
                (now_iso,),
            ).fetchone()
            if has_expired:
                with conn:
                    conn.execute(
                        "DELETE FROM jobs WHERE expires_at IS NOT NULL AND expires_at <> '' AND expires_at <= ?",
                        (now_iso,),
                    )
        except Exception:
            pass
        rows = conn.execute(
            """
            SELECT id, filename, created_at, company_name, cnpj, period, account_code,
                   initial_balance, final_reported_balance, total_credits, total_debits,
                   period_net_movement, status, account_type, math_validation_status,
                   user_id, expires_at, extensions_count
            FROM jobs
            WHERE user_id = ? AND (expires_at IS NULL OR expires_at = '' OR expires_at > ?)
            ORDER BY created_at DESC
            LIMIT 50
            """,
            (user["id"], now_iso),
        ).fetchall()
        return [_enrich_retention_fields(dict(r), now_dt) for r in rows]
    finally:
        conn.close()


@router.post("/jobs/{job_id}/extend")
def extend_job_retention_endpoint(
    job_id: str,
    body: Optional[Dict[str, Any]] = None,
    authorization: Optional[str] = Header(None),
):
    """Prorroga o prazo de retenção de um Razão salvo (padrão +3 dias)."""
    from app.auth import get_current_user, assert_job_owner
    from datetime import timedelta as _td
    auth_u = get_current_user(authorization)
    now_dt = _utc_now()

    req_days = DEFAULT_BALANCE_SHEET_MAP_TTL_DAYS
    if body and body.get("days") is not None:
        try:
            req_days = max(1, min(30, int(body.get("days"))))
        except (ValueError, TypeError):
            req_days = DEFAULT_BALANCE_SHEET_MAP_TTL_DAYS

    conn = get_connection()
    try:
        assert_job_owner(conn, job_id, auth_u)
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Arquivo de razão não encontrado ou já expirado.")
        cur_exp_raw = row["expires_at"] if "expires_at" in row.keys() else None
        cur_exp = _parse_utc_iso(cur_exp_raw) if cur_exp_raw else now_dt
        base_dt = cur_exp if cur_exp > now_dt else now_dt
        new_exp_iso = _fmt_utc_iso(base_dt + _td(days=req_days))
        cur_ext = int(row["extensions_count"] or 0) if "extensions_count" in row.keys() else 0
        new_ext = cur_ext + 1

        with conn:
            conn.execute(
                "UPDATE jobs SET expires_at = ?, extensions_count = ? WHERE id = ? AND user_id = ?",
                (new_exp_iso, new_ext, job_id, auth_u["id"]),
            )
        updated = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return {
            **_enrich_retention_fields(dict(updated), now_dt),
            "extended_days": req_days,
        }
    finally:
        conn.close()

@router.get("/reconciliation/{job_id}/summary")
def get_job_summary(
    job_id: str,
    include_reconciled: bool = False,
    authorization: Optional[str] = Header(None),
):
    from app.auth import get_current_user, assert_job_owner
    current_user = get_current_user(authorization)
    conn = get_connection()
    try:
        assert_job_owner(conn, job_id, current_user)
        job_row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not job_row:
            raise HTTPException(status_code=404, detail="Job não encontrado.")
        job_data = dict(job_row)
        
        # Load summary & math audit
        math_explanation = json.loads(job_data["math_explanation"]) if job_data["math_explanation"] else {}
        meta = json.loads(job_data["metadata_json"]) if job_data["metadata_json"] else {}
        summary = refresh_live_summary(conn, job_id, meta.get("summary", {}))
        summary["composition_v3"] = current_composition(conn, job_data)

        # CONCILIA_V5_CLOSING_29E4
        from app.engine.closing_v5 import closing_summary_v5

        summary["closing_v5"] = closing_summary_v5(
            job_data, summary["composition_v3"]
        )

        
        # Get counts
        counts = conn.execute("""
        SELECT 
            status, COUNT(*) as cnt, SUM(CAST(amount AS REAL)) as total_amt
        FROM transactions 
        WHERE job_id = ?
        GROUP BY status
        """, (job_id,)).fetchall()
        
        # CONCILIA_V5_MONTHLY_29E3B
        from app.engine.monthly_v5 import monthly_evolution_v5
        monthly_evolution = monthly_evolution_v5(conn, job_id)
        status_distribution = [dict(c) for c in counts]
        
        result = {
            "job": job_data,
            "summary": summary,
            "math_audit": math_explanation,
            "status_distribution": status_distribution,
            "monthly_evolution": monthly_evolution
        }
        if include_reconciled:
            result["reconciled"] = list_reconciled_pairs(conn, job_id)
        return result
    finally:
        conn.close()

@router.get("/reconciliation/{job_id}/transactions")
def get_transactions(
    job_id: str,
    trans_type: Optional[str] = None,
    status: Optional[str] = None,
    search: Optional[str] = None,
    authorization: Optional[str] = Header(None)
):
    from app.auth import get_current_user, assert_job_owner
    current_user = get_current_user(authorization)
    conn = get_connection()
    try:
        assert_job_owner(conn, job_id, current_user)
    except HTTPException:
        conn.close()
        raise
    query = "SELECT * FROM transactions WHERE job_id = ?"
    params = [job_id]
    
    if trans_type:
        query += " AND trans_type = ?"
        params.append(trans_type)
    if status:
        query += " AND status = ?"
        params.append(status)
    if search:
        query += " AND (extracted_nf LIKE ? OR extracted_supplier LIKE ? OR history LIKE ?)"
        s = f"%{search}%"
        params.extend([s, s, s])
        
    query += " ORDER BY row_index ASC"
    rows = conn.execute(query, params).fetchall()
    items = [dict(r) for r in rows]
    conn.close()
    return items

@router.get("/reconciliation/{job_id}/reconciled")
def get_reconciled_pairs(job_id: str, match_type: Optional[str] = None, authorization: Optional[str] = Header(None)):
    from app.auth import get_current_user, assert_job_owner
    current_user = get_current_user(authorization)
    conn = get_connection()

    try:
        assert_job_owner(conn, job_id, current_user)
        return list_reconciled_pairs(conn, job_id, match_type)
    finally:
        conn.close()


def list_reconciled_pairs(conn, job_id: str, match_type: Optional[str] = None):
    query = """
        SELECT r.*,
            i.remaining_amount AS invoice_remaining,
            i.matched_amount AS invoice_total_matched,
            i.status AS invoice_status,
            p.remaining_amount AS payment_remaining,
            p.status AS payment_status
        FROM reconciliations r
        LEFT JOIN transactions i
            ON i.id = r.invoice_trans_id
            AND i.job_id = r.job_id
        LEFT JOIN transactions p
            ON p.id = r.payment_trans_id
            AND p.job_id = r.job_id
        WHERE r.job_id = ? AND r.status != 'UNDONE'
    """

    params = [job_id]

    if match_type:
        query += " AND r.match_type = ?"
        params.append(match_type)

    query += " ORDER BY r.nf ASC"

    items = []

    for row in conn.execute(query, params):

        item = dict(row)

        inv_rem = item.get("invoice_remaining")
        pay_rem = item.get("payment_remaining")

        if item["status"] != "CONFIRMED":
            status = {
                "PENDING_REVIEW": "Pendente",
                "REJECTED": "Rejeitado"
            }.get(item["status"], item["status"])

        elif item["match_type"] == "REVERSAL":
            status = "Estorno"

        elif item["match_type"] == "CENT_DIFFERENCE":
            status = "Divergencia de centavos"

        elif inv_rem is None or pay_rem is None:
            status = "Vinculo a revisar"

        elif (
            item.get("invoice_status") == "DIVERGENCIA_CENTAVOS"
            or item.get("payment_status") == "DIVERGENCIA_CENTAVOS"
        ):
            status = "Divergencia de centavos"

        elif money(inv_rem) > 0 or money(pay_rem) > 0:
            status = "Parcial"

        elif money(inv_rem) == 0 and money(pay_rem) == 0:
            status = "Quitado"

        else:
            status = "Revisar saldo"

        item["display_status"] = status

        original = money(item.get("invoice_amount"))
        accumulated = item.get("invoice_total_matched")

        item["paid_percentage"] = (
            round(float(money(accumulated) / original * 100), 2)
            if original > 0 and accumulated is not None
            else None
        )

        items.append(item)

    return items


@router.get("/reconciliation/{job_id}/open")
def get_open_invoices(job_id: str, authorization: Optional[str] = Header(None)):
    from app.engine.reconciler import v5_reference
    from app.auth import get_current_user, assert_job_owner
    current_user = get_current_user(authorization)
    conn = get_connection()
    try:
        assert_job_owner(conn, job_id, current_user)
        job = conn.execute("SELECT account_type FROM jobs WHERE id = ?", (job_id,)).fetchone()
        acc_type = job["account_type"] if job and "account_type" in job.keys() else "PAYABLE"
        inv_type = "DEBIT" if acc_type == "RECEIVABLE" else "CREDIT"

        rows = conn.execute("""
        SELECT * FROM transactions 
        WHERE job_id = ? AND trans_type = ? AND CAST(remaining_amount AS REAL) > 0
        ORDER BY trans_date ASC
        """, (job_id, inv_type)).fetchall()
        items = []
        for r in rows:
            d = dict(r)
            if not d.get("extracted_nf") or str(d.get("extracted_nf")).strip() in ("S/N", "0", ""):
                ref = v5_reference(d)
                if ref and ref not in ("S/N", "0"):
                    d["extracted_nf"] = ref
            items.append(d)
        return items
    finally:
        conn.close()

@router.get("/reconciliation/{job_id}/divergences")
def get_divergences(job_id: str, authorization: Optional[str] = Header(None)):
    from app.engine.reconciler import v5_reference
    from app.engine.opening_storage_v5 import opening_state
    from app.auth import get_current_user, assert_job_owner
    current_user = get_current_user(authorization)
    conn = get_connection()
    try:
        assert_job_owner(conn, job_id, current_user)
        job = conn.execute("SELECT account_type FROM jobs WHERE id = ?", (job_id,)).fetchone()
        acc_type = job["account_type"] if job and "account_type" in job.keys() else "PAYABLE"
        pay_type = "CREDIT" if acc_type == "RECEIVABLE" else "DEBIT"

        # Cent differences and unmapped payments
        pairs = conn.execute("""
        SELECT * FROM reconciliations
        WHERE job_id = ? AND match_type IN ('CENT_DIFFERENCE', 'PARTIAL') AND status = 'CONFIRMED'
        ORDER BY nf ASC
        """, (job_id,)).fetchall()
        
        unmapped_payments = conn.execute("""
        SELECT * FROM transactions
        WHERE job_id = ? AND trans_type = ? AND CAST(remaining_amount AS REAL) > 0
        ORDER BY trans_date ASC
        """, (job_id, pay_type)).fetchall()
        
        debits = []
        for u in unmapped_payments:
            d = dict(u)
            if not d.get("extracted_nf") or str(d.get("extracted_nf")).strip() in ("S/N", "0", ""):
                ref = v5_reference(d)
                if ref and ref not in ("S/N", "0"):
                    d["extracted_nf"] = ref
            debits.append(d)

        _, opening_rows, _ = opening_state(conn, job_id, account_type=acc_type)
        inv_type = "DEBIT" if acc_type == "RECEIVABLE" else "CREDIT"
        opening_pending = []
        for row in opening_rows:
            value = money(row["value"])
            if not value:
                continue
            side = "DEBIT" if value > 0 else "CREDIT"
            opening_pending.append({
                "id": f"opening:{row['opening_index']}",
                "job_id": job_id,
                "row_index": row.get("row_index") or row["opening_index"] + 1,
                "trans_date": row.get("trans_date") or "",
                "history": row.get("history") or "",
                "trans_type": side,
                "extracted_nf": row.get("extracted_nf"),
                "extracted_supplier": row.get("extracted_supplier"),
                "amount": row["original"],
                "status": row["status"],
                "matched_amount": row["matched_amount"],
                "remaining_amount": row["remaining_amount"],
                "is_reversal": 0,
                "is_duplicate": 0,
                "opening": {
                    "index": row["opening_index"],
                    "hash": row["opening_hash"],
                    "can_match": side == inv_type,
                },
            })

        return {
            "opening_pending": opening_pending,
            "divergent_pairs": [dict(p) for p in pairs],
            "unmapped_debits": debits
        }
    finally:
        conn.close()

@router.get("/reconciliation/{job_id}/supplier-summary")
def get_supplier_summary(job_id: str, authorization: Optional[str] = Header(None)):
    from app.engine.full_snapshot_v5 import supplier_summary_v5
    from app.auth import get_current_user, assert_job_owner
    current_user = get_current_user(authorization)
    conn = get_connection()
    try:
        assert_job_owner(conn, job_id, current_user)
        rows = conn.execute(
            "SELECT * FROM transactions WHERE job_id = ?",
            (job_id,)
        ).fetchall()
        tx = [dict(r) for r in rows]
        return supplier_summary_v5(tx)
    finally:
        conn.close()

@router.post("/reconciliation/{job_id}/manual-match")
def manual_match(job_id: str, payload: ManualMatchRequest, authorization: Optional[str] = Header(None)):
    from decimal import Decimal
    from fastapi import HTTPException
    from datetime import datetime
    import uuid
    import logging
    from app.auth import get_current_user, assert_job_owner
    current_user = get_current_user(authorization)

    # CONCILIA_V5_MANUAL_SAFETY_30A3A
    from app.engine.manual_safety_v5 import (
        validate_manual_links_v5,
        validate_manual_composition_v5,
        validate_manual_transition_v5,
        validate_manual_result_v5,
    )

    def dec(value):
        return Decimal(str(value or 0)).quantize(
            Decimal("0.01")
        )

    conn = get_connection()

    try:
        assert_job_owner(conn, job_id, current_user)
        job_row = lock_reconciliation_job(conn, job_id)

        if not job_row:

            raise HTTPException(
                404, "Documento nao encontrado."
            )

        job = dict(job_row)

        inv_row = conn.execute(
            "SELECT * FROM transactions WHERE id=? AND job_id=?",
            (payload.invoice_trans_id, job_id)
        ).fetchone()

        pay_row = conn.execute(
            "SELECT * FROM transactions WHERE id=? AND job_id=?",
            (payload.payment_trans_id, job_id)
        ).fetchone()

        if not inv_row or not pay_row:
            raise HTTPException(
                404, "Lancamento nao encontrado."
            )

        inv = dict(inv_row)
        pay = dict(pay_row)

        acc_type = job.get("account_type", "PAYABLE")
        if acc_type == "RECEIVABLE":
            if inv["trans_type"] != "DEBIT" or pay["trans_type"] != "CREDIT":
                raise HTTPException(
                    400, "Selecione uma nota/faturamento a receber (débito) e um recebimento (crédito)."
                )
        else:
            if inv["trans_type"] != "CREDIT" or pay["trans_type"] != "DEBIT":
                raise HTTPException(
                    400, "Selecione uma provisão a pagar (crédito) e um pagamento (débito)."
                )

        if any(
            t.get("is_reversal") or t.get("is_duplicate")
            for t in (inv, pay)
        ):
            raise HTTPException(
                409, "Estorno ou duplicidade exige revisao."
            )

        try:

            invoice_before = validate_manual_links_v5(
                conn, job_id, inv, account_type=acc_type
            )

            payment_before = validate_manual_links_v5(
                conn, job_id, pay, account_type=acc_type
            )

            composition_before = current_composition(
                conn, job
            )

            validate_manual_composition_v5(
                composition_before
            )

        except ValueError as exc:

            raise HTTPException(409, str(exc))


        # CONCILIA_V5_STALE_APPROVAL_30A3C1
        from app.engine.manual_safety_v5 import (
            validate_expected_residuals_v5
        )

        try:

            validate_expected_residuals_v5(
                payload,
                inv["remaining_amount"],
                pay["remaining_amount"]
            )

        except ValueError as exc:

            raise HTTPException(409, str(exc))


        # CONCILIA_V5_SERVER_APPROVAL_30A3C3A
        from app.engine.manual_safety_v5 import (
            validate_suggestion_approval_v5
        )

        approval_metadata = None

        if payload.approval_source in (
            "SUGGESTION", "BATCH"
        ):

            current_transactions = [
                dict(r) for r in conn.execute(
                    "SELECT * FROM transactions WHERE job_id=?",
                    (job_id,)
                )
            ]

            current_candidates = build_suggestions_v5(
                current_transactions, account_type=acc_type
            )

            try:

                approval_metadata = (
                    validate_suggestion_approval_v5(
                        payload,
                        inv,
                        pay,
                        current_candidates
                    )
                )

            except ValueError as exc:

                raise HTTPException(409, str(exc))

        inv_rem = dec(inv["remaining_amount"])
        pay_rem = dec(pay["remaining_amount"])

        if inv_rem <= 0 or pay_rem <= 0:
            raise HTTPException(
                409, "Lancamento ja liquidado. Atualize a tela."
            )

        existing = conn.execute(
            """
            SELECT id FROM reconciliations
            WHERE job_id=?
            AND invoice_trans_id=?
            AND payment_trans_id=?
            AND status='CONFIRMED'
            """,
            (job_id, inv["id"], pay["id"])
        ).fetchone()

        if existing:
            raise HTTPException(
                409, "Esta baixa ja foi registrada."
            )

        matched = min(inv_rem, pay_rem)

        for t in (inv, pay):
            remaining = dec(t["remaining_amount"]) - matched
            accumulated = dec(t["matched_amount"]) + matched

            conn.execute(
                """
                UPDATE transactions
                SET matched_amount=?,
                    remaining_amount=?,
                    status=?
                WHERE id=? AND job_id=?
                """,
                (
                    str(accumulated),
                    str(remaining),
                    "CONCILIADO" if remaining == 0 else "PARCIAL",
                    t["id"],
                    job_id
                )
            )

        rec_id = str(uuid.uuid4())
        now = datetime.now().isoformat()

        from app.engine.reconciler import v5_reference
        from app.engine.extractor import extract_fallback_number

        match_nf = (
            v5_reference(inv)
            or v5_reference(pay)
            or extract_fallback_number(inv.get("history"))
            or extract_fallback_number(pay.get("history"))
            or inv.get("extracted_nf")
            or pay.get("extracted_nf")
            or "S/N"
        )

        conn.execute(
            """
            INSERT INTO reconciliations (
                id, job_id, match_type,
                invoice_trans_id, payment_trans_id,
                nf, supplier, invoice_amount,
                payment_amount, reconciled_amount,
                difference, confidence_score,
                status, match_notes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rec_id,
                job_id,
                "MANUAL",
                inv["id"],
                pay["id"],
                match_nf,
                inv.get("extracted_supplier") or pay.get("extracted_supplier"),
                str(dec(inv["amount"])),
                str(dec(pay["amount"])),
                str(matched),
                str(inv_rem - pay_rem),
                1.0,
                "CONFIRMED",
                getattr(payload, "notes", None) or "Baixa aprovada pelo usuario.",
                now
            )
        )

        conn.execute(
            """
            UPDATE reconciliations
            SET status='REJECTED'
            WHERE job_id=?
            AND invoice_trans_id=?
            AND payment_trans_id=?
            AND status='PENDING_REVIEW'
            """,
            (job_id, inv["id"], pay["id"])
        )


        import json

        approval_audit = {
            "reconciliation_id": rec_id,
            "invoice_trans_id": inv["id"],
            "payment_trans_id": pay["id"],
            "amount": str(matched),
            "invoice_remaining_before": str(inv_rem),
            "payment_remaining_before": str(pay_rem),
            "invoice_remaining_after": str(inv_rem - matched),
            "payment_remaining_after": str(pay_rem - matched),
            "approval_source": payload.approval_source,
            # CONCILIA_V5_STRICT_APPROVAL_30A3C4D
            "review_confirmed": payload.confirm_review,
            "expected_invoice_remaining": payload.expected_invoice_remaining,
            "expected_payment_remaining": payload.expected_payment_remaining,
            "approval_metadata": approval_metadata,
            "notes": payload.notes
        }

        conn.execute(
            """
            INSERT INTO audit_logs (
                id, job_id, action, details, timestamp
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()),
                job_id,
                "MANUAL_MATCH",
                json.dumps(approval_audit, ensure_ascii=False),
                now
            )
        )

        try:

            invoice_after = dict(conn.execute(
                "SELECT * FROM transactions WHERE id=? AND job_id=?",
                (inv["id"], job_id)
            ).fetchone())

            payment_after = dict(conn.execute(
                "SELECT * FROM transactions WHERE id=? AND job_id=?",
                (pay["id"], job_id)
            ).fetchone())

            validate_manual_result_v5(
                invoice_before,
                invoice_after,
                matched
            )

            validate_manual_result_v5(
                payment_before,
                payment_after,
                matched
            )

            composition_after = current_composition(
                conn, job
            )

            validate_manual_transition_v5(
                composition_before,
                composition_after
            )

        except ValueError as exc:

            raise HTTPException(409, str(exc))

        conn.commit()

        return {
            "success": True,
            "reconciliation_id": rec_id,
            "reconciled_amount": str(matched),
            "invoice_remaining": str(inv_rem - matched),
            "payment_remaining": str(pay_rem - matched),
            "refresh_required": True
        }

    except HTTPException:
        conn.rollback()
        raise

    except Exception:
        conn.rollback()
        logging.exception("Falha na conciliacao manual V5")
        raise HTTPException(
            500,
            "Nao foi possivel concluir a baixa. Nenhum valor foi alterado."
        )

    finally:
        conn.close()


@router.get("/reconciliation/{job_id}/export/excel")
def export_excel(job_id: str, token: Optional[str] = Query(None), authorization: Optional[str] = Header(None)):

    # CONCILIA_V5_FULL_EXCEL_ROUTE_25G
    from app.auth import get_current_user_or_token, assert_job_owner
    current_user = get_current_user_or_token(authorization, token)

    import logging
    import re
    import unicodedata

    from fastapi.responses import Response

    from app.engine.full_snapshot_v5 import (
        collect_full_snapshot_v5,
    )

    from app.engine.full_workbook_v5 import (
        build_full_workbook_v5,
    )

    logger = logging.getLogger(__name__)

    conn = None
    output = None

    try:

        conn = get_connection()
        assert_job_owner(conn, job_id, current_user)

        try:

            sheets = collect_full_snapshot_v5(
                conn, job_id
            )

        except LookupError as exc:

            raise HTTPException(
                status_code=404,
                detail="Documento inexistente."
            ) from exc

        finally:

            conn.close()
            conn = None

        report = sheets["Resumo gerencial"][0]

        company = str(
            report.get("Empresa") or "Relatorio"
        )

        company = unicodedata.normalize(
            "NFKD", company
        ).encode(
            "ascii", "ignore"
        ).decode("ascii")

        company = re.sub(
            r"[^A-Za-z0-9_-]+",
            "_",
            company
        ).strip("_-")[:40]

        if not company:

            company = "Relatorio"

        safe_id = re.sub(
            r"[^A-Za-z0-9_-]+",
            "_",
            str(job_id)
        )[:12]

        filename = (
            f"CONCILIA_AI_V5_{company}_"
            f"{safe_id}.xlsx"
        )

        output = build_full_workbook_v5(
            sheets
        )

        content = output.getvalue()

        if not content.startswith(b"PK"):
            raise RuntimeError(
                "Arquivo Excel invalido."
            )

        return Response(
            content=content,
            media_type=(
                "application/vnd.openxmlformats-"
                "officedocument.spreadsheetml.sheet"
            ),
            headers={
                "Content-Disposition":
                    f'attachment; filename="{filename}"',

                "Cache-Control":
                    "no-store, no-cache, must-revalidate",

                "Pragma":
                    "no-cache",

                "X-Content-Type-Options":
                    "nosniff",
            }
        )

    except HTTPException:

        raise

    except Exception as exc:

        logger.exception(
            "Falha na exportacao Excel V5. "
            "Documento: %s",
            job_id
        )

        raise HTTPException(
            status_code=500,
            detail=(
                "Nao foi possivel gerar o Excel completo. "
                "Consulte o log do sistema."
            )
        ) from exc

    finally:

        if output is not None:
            output.close()

        if conn is not None:
            conn.close()

@router.get("/reconciliation/{job_id}/export/pdf")
def export_pdf(job_id: str, token: Optional[str] = Query(None), authorization: Optional[str] = Header(None)):

    # CONCILIA_V5_FULL_PDF_ROUTE_26_TURBO
    from app.auth import get_current_user_or_token, assert_job_owner
    current_user = get_current_user_or_token(authorization, token)

    import logging
    import re
    import unicodedata

    from fastapi.responses import Response

    from app.engine.full_snapshot_v5 import (
        collect_full_snapshot_v5,
    )

    from app.engine.full_pdf_v5 import (
        build_full_pdf_v5,
    )

    logger = logging.getLogger(__name__)

    conn = None
    output = None

    try:

        conn = get_connection()
        assert_job_owner(conn, job_id, current_user)

        try:

            sheets = collect_full_snapshot_v5(
                conn, job_id
            )

        except LookupError as exc:

            raise HTTPException(
                status_code=404,
                detail="Documento inexistente."
            ) from exc

        finally:

            conn.close()
            conn = None

        report = sheets["Resumo gerencial"][0]

        company = str(
            report.get("Empresa") or "Relatorio"
        )

        company = unicodedata.normalize(
            "NFKD", company
        ).encode(
            "ascii", "ignore"
        ).decode("ascii")

        company = re.sub(
            r"[^A-Za-z0-9_-]+",
            "_",
            company,
        ).strip("_-")[:40]

        company = company or "Relatorio"

        safe_id = re.sub(
            r"[^A-Za-z0-9_-]+",
            "_",
            str(job_id),
        )[:12]

        filename = (
            f"CONCILIA_AI_V5_{company}_{safe_id}.pdf"
        )

        output = build_full_pdf_v5(sheets)

        return Response(
            content=output.getvalue(),
            media_type="application/pdf",
            headers={
                "Content-Disposition":
                    f'attachment; filename="{filename}"',

                "Cache-Control":
                    "no-store, no-cache, must-revalidate",

                "Pragma": "no-cache",

                "X-Content-Type-Options": "nosniff",
            }
        )

    except HTTPException:

        raise

    except Exception as exc:

        logger.exception(
            "Falha na exportacao PDF V5: %s",
            job_id,
        )

        raise HTTPException(
            status_code=500,
            detail=(
                "Nao foi possivel gerar o PDF completo. "
                "Consulte o log do sistema."
            )
        ) from exc

    finally:

        if output is not None:
            output.close()

        if conn is not None:
            conn.close()


# CONCILIA AI V2 - History management (Strictly isolated per user)
@router.delete("/history")
def delete_history_v2(authorization: Optional[str] = Header(None)):
    from app.auth import get_current_user
    current_user = get_current_user(authorization)
    conn = get_connection()
    try:
        user_jobs = conn.execute("SELECT id FROM jobs WHERE user_id = ?", (current_user["id"],)).fetchall()
        job_ids = [r["id"] for r in user_jobs]
        with conn:
            for jid in job_ids:
                conn.execute("DELETE FROM reconciliations WHERE job_id = ?", (jid,))
                try:
                    conn.execute("DELETE FROM opening_matches_v5 WHERE job_id = ?", (jid,))
                except Exception:
                    pass
                try:
                    conn.execute("DELETE FROM opening_compositions WHERE job_id = ?", (jid,))
                except Exception:
                    pass
                try:
                    conn.execute("DELETE FROM audit_logs WHERE job_id = ?", (jid,))
                except Exception:
                    pass
                conn.execute("DELETE FROM transactions WHERE job_id = ?", (jid,))
                conn.execute("DELETE FROM jobs WHERE id = ? AND user_id = ?", (jid, current_user["id"]))
        return {"success": True, "deleted_count": len(job_ids)}
    finally:
        conn.close()


@router.delete("/history/{job_id}")
def delete_history_job_v2(job_id: str, authorization: Optional[str] = Header(None)):
    from app.auth import get_current_user, assert_job_owner
    current_user = get_current_user(authorization)
    conn = get_connection()
    try:
        assert_job_owner(conn, job_id, current_user)
        with conn:
            conn.execute("DELETE FROM reconciliations WHERE job_id = ?", (job_id,))
            try:
                conn.execute("DELETE FROM opening_matches_v5 WHERE job_id = ?", (job_id,))
            except Exception:
                pass
            try:
                conn.execute("DELETE FROM opening_compositions WHERE job_id = ?", (job_id,))
            except Exception:
                pass
            try:
                conn.execute("DELETE FROM audit_logs WHERE job_id = ?", (job_id,))
            except Exception:
                pass
            conn.execute("DELETE FROM transactions WHERE job_id = ?", (job_id,))
            result = conn.execute(
                "DELETE FROM jobs WHERE id = ? AND user_id = ?", (job_id, current_user["id"])
            )
            if result.rowcount == 0:
                raise HTTPException(
                    status_code=404,
                    detail="Documento nao encontrado."
                )
        return {"success": True}
    finally:
        conn.close()

@router.post("/reconciliation/{job_id}/opening/preview")
async def opening_preview(
    job_id: str,
    file: UploadFile = File(...),
    header_row: Optional[int] = Form(None),
    authorization: Optional[str] = Header(None)
):
    from app.auth import get_current_user, assert_job_owner
    current_user = get_current_user(authorization)
    from app.operations_security_v5 import validate_uploaded_file_v5
    validate_uploaded_file_v5(file, allowed={".xls", ".xlsx", ".csv"})
    from app.engine.opening_import import inspect_opening_spreadsheet
    import tempfile
    from pathlib import Path

    suffix = Path(file.filename or '').suffix.lower()
    if suffix not in ('.xls', '.xlsx', '.csv'):
        raise HTTPException(400, "Formato não suportado. Por favor, envie uma planilha em formato Excel (.xls, .xlsx) ou CSV.")

    conn = get_connection()
    try:
        assert_job_owner(conn, job_id, current_user)
        job = conn.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
        if not job:
            raise HTTPException(404, f"Razão contábil base não encontrado no sistema (ID: {job_id}).")
        job_init = str(job['initial_balance'] or '0.00')
    finally:
        conn.close()

    try:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ('opening' + suffix)
            path.write_bytes(await file.read())
            res = inspect_opening_spreadsheet(str(path), custom_header_row=header_row)
            res['filename'] = file.filename
            res['job_initial_balance'] = job_init
            return res
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"Erro ao pré-visualizar a planilha de saldo anterior: {str(exc)}")


@router.post("/reconciliation/{job_id}/opening/validate")
async def opening_validate(
    job_id: str,
    file: UploadFile = File(...),
    header_row: int = Form(...),
    mapping_json: str = Form(...),
    authorization: Optional[str] = Header(None)
):
    from app.auth import get_current_user, assert_job_owner
    current_user = get_current_user(authorization)
    from app.operations_security_v5 import validate_uploaded_file_v5
    validate_uploaded_file_v5(file, allowed={".xls", ".xlsx", ".csv"})
    from app.engine.opening_import import validate_opening_spreadsheet
    import tempfile
    from pathlib import Path

    suffix = Path(file.filename or '').suffix.lower()
    if suffix not in ('.xls', '.xlsx', '.csv'):
        raise HTTPException(400, "Formato não suportado. Por favor, envie uma planilha em formato Excel (.xls, .xlsx) ou CSV.")

    try:
        mapping = json.loads(mapping_json)
        if not isinstance(mapping, dict):
            raise ValueError("Mapeamento inválido.")
    except Exception:
        raise HTTPException(400, "JSON de mapeamento inválido.")

    conn = get_connection()
    try:
        assert_job_owner(conn, job_id, current_user)
        job = conn.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
        if not job:
            raise HTTPException(404, f"Razão contábil base não encontrado no sistema (ID: {job_id}).")
        job_init = str(job['initial_balance'] or '0.00')
        acc_type = job['account_type'] if 'account_type' in job.keys() and job['account_type'] else 'PAYABLE'
    finally:
        conn.close()

    try:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ('opening' + suffix)
            path.write_bytes(await file.read())
            res = validate_opening_spreadsheet(str(path), header_row=header_row, column_mapping=mapping, job_initial_balance=job_init, account_type=acc_type)
            return res
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"Erro ao validar a planilha de saldo anterior: {str(exc)}")


@router.post("/reconciliation/{job_id}/opening")
async def attach_opening(
    job_id: str,
    file: UploadFile = File(...),
    header_row: Optional[int] = Form(None),
    column_mapping: Optional[str] = Form(None),
    authorization: Optional[str] = Header(None)
):
    from app.auth import get_current_user, assert_job_owner
    current_user = get_current_user(authorization)
    from app.operations_security_v5 import validate_uploaded_file_v5
    validate_uploaded_file_v5(file, allowed={".xls", ".xlsx", ".csv"})
    from app.engine.opening_import import read_opening
    from pathlib import Path
    import tempfile
    suffix = Path(file.filename or '').suffix.lower()
    if suffix not in ('.xls', '.xlsx', '.csv'):
        raise HTTPException(400, "Formato não suportado. Por favor, envie uma planilha em formato Excel (.xls ou .xlsx) ou CSV.")

    conn = get_connection()
    try:
        assert_job_owner(conn, job_id, current_user)
        job = conn.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
        if not job:
            raise HTTPException(
                404,
                f"Razão contábil base não encontrado no sistema (ID: {job_id}). "
                "Para anexar a planilha de saldo anterior, é necessário selecionar ou importar primeiro o Razão Contábil da empresa."
            )
        acc_type = job['account_type'] if 'account_type' in job.keys() and job['account_type'] else 'PAYABLE'
        init_val = money(job['initial_balance'])
        if not init_val or init_val == Decimal('0.00'):
            raise HTTPException(
                400,
                f"O razão contábil selecionado ('{job['company_name']}') possui saldo anterior zerado (R$ 0,00). "
                "A planilha de saldo anterior só deve ser anexada quando o razão possui saldo inicial a comprovar."
            )
    finally:
        conn.close()

    mapping_dict = None
    if column_mapping:
        try:
            mapping_dict = json.loads(column_mapping)
        except Exception:
            pass

    try:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/('opening'+suffix)
            path.write_bytes(await file.read())
            rows = read_opening(str(path), None, column_mapping=mapping_dict, header_row=header_row, account_type=acc_type)
            if not rows:
                raise HTTPException(
                    400,
                    f"A planilha '{file.filename}' foi lida, mas nenhum lançamento com valor/data foi identificado. "
                    "Certifique-se de que o arquivo possui colunas com Data, Histórico e Valor/Crédito."
                )
    except HTTPException:
        raise
    except Exception as exc:
        import logging
        logging.getLogger(__name__).error(f"Erro ao importar planilha de saldo anterior: {exc}", exc_info=True)
        raise HTTPException(
            400,
            f"Erro ao processar a planilha de saldo anterior ({file.filename}): {str(exc)}. "
            "Verifique se o formato do arquivo é válido."
        ) from exc
    conn = get_connection()
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")

            from app.engine.opening_storage_v5 import (
                ensure_opening_storage
            )

            ensure_opening_storage(conn)

            if conn.execute(
                "SELECT 1 FROM opening_matches_v5 WHERE job_id=? LIMIT 1",
                (job_id,)
            ).fetchone():
                raise HTTPException(
                    409,
                    "Já existem baixas vinculadas a este saldo anterior. "
                    "Para substituir a planilha, primeiro desfaça as baixas já registradas."
                )
            conn.execute('INSERT OR REPLACE INTO opening_compositions VALUES (?,?)',(job_id,json.dumps(rows,ensure_ascii=False)))
        return {'success': True, 'count': len(rows)}
    finally: conn.close()

@router.get('/reconciliation/{job_id}/export/tab/{tab}')
def export_tab(job_id: str, tab: str, token: Optional[str] = Query(None), authorization: Optional[str] = Header(None)):
    from app.auth import get_current_user_or_token, assert_job_owner
    effective_auth = authorization or (f"Bearer {token}" if token else None)
    current_user = get_current_user_or_token(authorization, token)
    from app.engine.tab_export import make_workbook
    from fastapi.responses import StreamingResponse
    conn=get_connection()
    try:
        assert_job_owner(conn, job_id, current_user)
        job=conn.execute('SELECT * FROM jobs WHERE id=?',(job_id,)).fetchone()
        if not job: raise HTTPException(404,'Documento inexistente')
        job=dict(job)
    finally: conn.close()
    if tab=='dashboard':
        data=get_job_summary(job_id, authorization=effective_auth)
        summary=data['summary']
        sheets={'Resumo':[{'Empresa':job['company_name'],'Periodo':job['period'],'Saldo anterior':job['initial_balance'],'Debitos':job['total_debits'],'Creditos':job['total_credits'],'Saldo final':job['final_reported_balance'],**{k:v for k,v in summary.items() if not isinstance(v,(dict,list))}}], 'Evolucao mensal':data['monthly_evolution'],'Status':data['status_distribution']}
    elif tab=='composition':
        from app.engine.full_export_v5 import clean_records
        from app.engine.tab_export import format_composition_export_rows

        result = get_job_summary(job_id, authorization=effective_auth)['summary']['composition_v3']
        sheets = {
            'Resumo': [{key: value for key, value in result.items()
                        if key not in ('rows', 'payment_details', 'opening_rows')}],
            'Composicao': format_composition_export_rows(result['rows']),
            'Detalhamento das Baixas': result['payment_details'],
        }
        if result['opening_rows']:
            sheets['Saldo anterior residual'] = clean_records(result['opening_rows'])
    elif tab=='reconciled': sheets={'Conciliados':get_reconciled_pairs(job_id, authorization=effective_auth)}
    elif tab=='open': sheets={'Notas em aberto':get_open_invoices(job_id, authorization=effective_auth)}
    elif tab=='divergences':
        d=get_divergences(job_id, authorization=effective_auth); sheets={'Divergencias':d['divergent_pairs'],'Debitos sem provisao':d['unmapped_debits']}
    elif tab=='manual': sheets={'Notas pendentes':get_open_invoices(job_id, authorization=effective_auth),'Pagamentos pendentes':get_divergences(job_id, authorization=effective_auth)['unmapped_debits']}

    # CONCILIA_V5_SUGGESTION_EXPORT_24B
    elif tab == 'suggestions':
        from app.engine.suggestion_export_v5 import (
            suggestion_sheets_v5
        )

        read_conn = get_connection()

        try:
            read_conn.execute("PRAGMA query_only=ON")
            read_conn.execute("BEGIN")

            current_job = read_conn.execute(
                "SELECT * FROM jobs WHERE id=?",
                (job_id,)
            ).fetchone()

            if not current_job:
                raise HTTPException(
                    404, "Documento inexistente."
                )

            transactions = [
                dict(r) for r in read_conn.execute(
                    "SELECT * FROM transactions WHERE job_id=?",
                    (job_id,)
                )
            ]

            items = build_suggestions_v5(transactions, account_type=dict(current_job).get("account_type", "PAYABLE"))

            sheets = suggestion_sheets_v5(
                dict(current_job), items
            )
            # CONCILIA_V5_FINANCIAL_EXPORT_25C
            from app.engine.suggestion_financial_v5 import enrich_current_sheets
            sheets = enrich_current_sheets(
                sheets,
                transactions
            )

        finally:
            read_conn.close()


    # CONCILIA_V5_OPENING_EXPORT_24C
    elif tab == 'opening-suggestions':
        from app.engine.opening_export_v5 import (
            opening_sheets_v5
        )
        from app.engine.opening_storage_v5 import (
            opening_state,
            opening_suggestions
        )

        read_conn = get_connection()

        try:
            read_conn.execute("PRAGMA query_only=ON")
            read_conn.execute("BEGIN")

            current_job = read_conn.execute(
                "SELECT * FROM jobs WHERE id=?",
                (job_id,)
            ).fetchone()

            if not current_job:
                raise HTTPException(
                    404, "Documento inexistente."
                )

            current_job = dict(current_job)

            original, rows, links = opening_state(
                read_conn, job_id
            )

            items = opening_suggestions(
                read_conn, job_id
            ) if original is not None else []

            c = current_composition(
                read_conn, current_job
            )

            sheets = opening_sheets_v5(
                current_job,
                original,
                rows,
                links,
                items,
                c
            )
            # CONCILIA_V5_FINANCIAL_EXPORT_25C
            from app.engine.suggestion_financial_v5 import enrich_opening_sheets
            financial_tx_v5 = [
                dict(r) for r in read_conn.execute(
                    "SELECT * FROM transactions WHERE job_id=?",
                    (current_job["id"],)
                )
            ]
            sheets = enrich_opening_sheets(
                sheets,
                rows,
                financial_tx_v5
            )

        finally:
            read_conn.close()

    elif tab=='suppliers': sheets={'Fornecedores':get_supplier_summary(job_id, authorization=effective_auth)}
    elif tab=='history': sheets={'Historico':[{k:j.get(k) for k in ('filename','company_name','cnpj','period','created_at','status','initial_balance','final_reported_balance')} for j in list_jobs(authorization=effective_auth)]}
    else: raise HTTPException(400,'Aba desconhecida')
    return StreamingResponse(make_workbook(sheets),media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',headers={'Content-Disposition':f'attachment; filename="ConciliaAI_{tab}_{job_id[:8]}.xlsx"'})



# CONCILIA_V5_SUGGESTIONS

def build_suggestions_v5(transactions, account_type="PAYABLE", stage=None, limit=None, offset=0):
    from app.engine.reconciler import (
        v5_reference,
        v5_supplier_match,
        v5_fiscal_equivalent,
        v5_has_reversal_marker,
        v5_extended_alias
    )
    from app.engine.extractor import extract_fallback_number
    from collections import Counter

    active = [
        t for t in transactions
        if money(t["remaining_amount"]) > 0
        and not t.get("is_duplicate")
        and not t.get("is_reversal")
        and not v5_has_reversal_marker(t)
        and t.get("status") not in (
            "DIVERGENCIA_CENTAVOS",
            "CENT_DIFFERENCE"
        )
    ]

    inv_trans_type = "DEBIT" if account_type == "RECEIVABLE" else "CREDIT"
    pay_trans_type = "CREDIT" if account_type == "RECEIVABLE" else "DEBIT"

    invoices = [
        t for t in active
        if t["trans_type"] == inv_trans_type
    ]

    payments = [
        t for t in active
        if t["trans_type"] == pay_trans_type
    ]

    # Pre-computa metadados de notas/faturamentos
    invoice_meta = []
    for inv in invoices:
        a = money(inv["remaining_amount"])
        nf1 = v5_reference(inv)
        if not nf1 or nf1 in ("S/N", "0"):
            fb1 = extract_fallback_number(inv.get("history"))
            if fb1:
                nf1 = fb1
        year_c = str(inv.get("trans_date") or "")[:4]
        alias1 = v5_extended_alias(nf1, year_c)
        invoice_meta.append((inv, a, nf1, alias1))

    # Indexa pagamentos por valor e por NF para busca O(1) instantânea
    payments_by_amount = {}
    payments_by_nf = {}
    for pay in payments:
        b = money(pay["remaining_amount"])
        nf2 = v5_reference(pay)
        if not nf2 or nf2 in ("S/N", "0"):
            fb2 = extract_fallback_number(pay.get("history"))
            if fb2:
                nf2 = fb2
        year_d = str(pay.get("trans_date") or "")[:4]
        alias2 = v5_extended_alias(nf2, year_d)

        entry = (pay, b, nf2, alias2)
        payments_by_amount.setdefault(b, []).append(entry)
        if nf2 and nf2 not in ("S/N", "0"):
            payments_by_nf.setdefault(nf2, []).append(entry)
        if alias2:
            payments_by_nf.setdefault(alias2, []).append(entry)

    suggestions = []
    counterparty_txt = "cliente" if account_type == "RECEIVABLE" else "fornecedor"

    for inv, a, nf1, alias1 in invoice_meta:
        candidates_seen = set()
        candidates = []

        # Target candidate pool by stage for maximum responsiveness and speed
        if stage == 1:
            # Stage 1: Exact matches only (same NF and same amount, or same supplier if NF absent)
            if nf1 and nf1 not in ("S/N", "0"):
                for entry in payments_by_nf.get(nf1, []):
                    if entry[1] == a and entry[0]["id"] not in candidates_seen:
                        candidates_seen.add(entry[0]["id"])
                        candidates.append(entry)
                        if len(candidates) >= 5:
                            break
            else:
                for entry in payments_by_amount.get(a, []):
                    if entry[0]["id"] not in candidates_seen and v5_supplier_match(inv, entry[0]):
                        candidates_seen.add(entry[0]["id"])
                        candidates.append(entry)
                        if len(candidates) >= 5:
                            break

        elif stage == 2:
            # Stage 2: Fiscal equivalent aliases only
            if alias1:
                for entry in payments_by_nf.get(alias1, []):
                    if entry[0]["id"] not in candidates_seen:
                        candidates_seen.add(entry[0]["id"])
                        candidates.append(entry)
                        if len(candidates) >= 5:
                            break

        elif stage == 3:
            # Stage 3: Partial payments on same NF (different amounts)
            if nf1 and nf1 not in ("S/N", "0"):
                for entry in payments_by_nf.get(nf1, []):
                    if entry[1] != a and entry[0]["id"] not in candidates_seen:
                        candidates_seen.add(entry[0]["id"])
                        candidates.append(entry)
                        if len(candidates) >= 5:
                            break

        elif stage == 4:
            # Stage 4: Same supplier and same amount, but different NFs
            for entry in payments_by_amount.get(a, []):
                nf2 = entry[2]
                if entry[0]["id"] not in candidates_seen and nf1 and nf2 and nf1 != nf2:
                    if v5_supplier_match(inv, entry[0]):
                        candidates_seen.add(entry[0]["id"])
                        candidates.append(entry)
                        if len(candidates) >= 3:
                            break

        elif stage == 5:
            # Stage 5: Same amount without supplier match (low evidence)
            for entry in payments_by_amount.get(a, []):
                if entry[0]["id"] not in candidates_seen and not v5_supplier_match(inv, entry[0]):
                    candidates_seen.add(entry[0]["id"])
                    candidates.append(entry)
                    if len(candidates) >= 2:
                        break

        else:
            # Stage None (All): search all candidates
            for entry in payments_by_amount.get(a, []):
                p = entry[0]
                if p["id"] not in candidates_seen:
                    candidates_seen.add(p["id"])
                    candidates.append(entry)
                    if len(candidates) >= 5:
                        break

            if nf1 and nf1 not in ("S/N", "0"):
                for entry in payments_by_nf.get(nf1, []):
                    p = entry[0]
                    if p["id"] not in candidates_seen:
                        candidates_seen.add(p["id"])
                        candidates.append(entry)
                        if len(candidates) >= 5:
                            break

            if alias1:
                for entry in payments_by_nf.get(alias1, []):
                    p = entry[0]
                    if p["id"] not in candidates_seen:
                        candidates_seen.add(p["id"])
                        candidates.append(entry)
                        if len(candidates) >= 5:
                            break

        for pay, b, nf2, alias2 in candidates:
            same_nf = bool(nf1 and nf2 and nf1 == nf2)
            different_nf = bool(nf1 and nf2 and nf1 != nf2)
            same_supplier = v5_supplier_match(inv, pay)
            same_value = a == b

            # CONCILIA_V5_FISCAL_SUGGESTIONS_30A2B
            fiscal_equivalent = (
                different_nf
                and same_supplier
                and v5_fiscal_equivalent(inv, pay)
            )

            if same_value and same_nf:
                score = 100
                reason = "Mesma NF e mesmo valor"
                category = "COMPATIVEL"

            elif fiscal_equivalent:
                score = 95 if same_value else 90

                reason = (
                    "Possivel equivalencia de numeracao fiscal; "
                    + f"{counterparty_txt} compativel; "
                    + (
                        "valor identico"
                        if same_value
                        else "valores diferentes, possivel baixa parcial"
                    )
                    + ". Exige aprovacao individual."
                )

                category = "DIVERGENCIA_NF"

            elif same_value and different_nf:
                score = 85 if same_supplier else 60
                reason = "Valores iguais com NFs diferentes"
                category = "DIVERGENCIA_NF"

            elif same_value and same_supplier:
                score = 95
                reason = f"Mesmo {counterparty_txt} e valor"
                category = "COMPATIVEL"

            elif same_nf:
                score = 90
                reason = "Mesma NF com possibilidade de baixa parcial"
                category = "PARCIAL"

            elif same_value:
                score = 40
                reason = "Mesmo valor sem outra evidencia"
                category = "BAIXA_EVIDENCIA"

            else:
                continue

            # Stage-based post filtering to guarantee purity per stage
            if stage == 1 and (category != "COMPATIVEL" or score < 95):
                continue
            if stage == 2 and not fiscal_equivalent:
                continue
            if stage == 3 and category != "PARCIAL":
                continue
            if stage == 4 and (category != "DIVERGENCIA_NF" or not same_supplier):
                continue
            if stage == 5 and (category != "BAIXA_EVIDENCIA" and same_supplier):
                continue

            suggestions.append({
                "id": inv["id"] + ":" + pay["id"],
                "invoice_trans_id": inv["id"],
                "payment_trans_id": pay["id"],
                "invoice_nf": nf1 or "S/N",
                "payment_nf": nf2 or "S/N",
                "invoice_supplier": inv.get("extracted_supplier"),
                "payment_supplier": pay.get("extracted_supplier"),
                "invoice_date": inv.get("trans_date"),
                "payment_date": pay.get("trans_date"),
                "invoice_history": inv.get("history"),
                "payment_history": pay.get("history"),
                "invoice_remaining": str(a),
                "payment_remaining": str(b),
                "suggested_amount": str(min(a,b)),
                "invoice_after": str(a-min(a,b)),
                "payment_after": str(b-min(a,b)),
                "score": score,
                "reason": reason,
                "category": category,
                "fiscal_equivalent": bool(fiscal_equivalent),
                "requires_individual_review": (
                    category != "COMPATIVEL"
                )
            })

            # Evita explosão combinatória em arquivos massivos (teto seguro por etapa)
            if stage is not None and len(suggestions) >= 2000:
                break

    inv_counts = Counter(
        s["invoice_trans_id"] for s in suggestions
    )

    pay_counts = Counter(
        s["payment_trans_id"] for s in suggestions
    )

    for s in suggestions:
        s["ambiguous"] = (
            inv_counts[s["invoice_trans_id"]] > 1
            or pay_counts[s["payment_trans_id"]] > 1
        )

        s["batch_eligible"] = (
            not s["ambiguous"]
            and s["category"] == "COMPATIVEL"
            and not s["requires_individual_review"]
            and not s["fiscal_equivalent"]
            and s["score"] >= 95
        )

    for s in suggestions:
        if s["ambiguous"]:
            s["requires_individual_review"] = True

    sorted_s = sorted(
        suggestions,
        key=lambda s: (
            -s["score"],
            s["ambiguous"],
            s["invoice_date"] or "",
            s["id"]
        )
    )

    if limit is not None:
        try:
            limit_val = int(limit)
            offset_val = int(offset) if offset is not None else 0
            return sorted_s[offset_val : offset_val + limit_val]
        except (ValueError, TypeError):
            pass
    return sorted_s


@router.get("/reconciliation/{job_id}/suggestions")
def get_suggestions_v5(
    job_id: str,
    stage: Optional[int] = Query(None),
    limit: Optional[int] = Query(None),
    offset: int = Query(0),
    authorization: Optional[str] = Header(None)
):
    from app.auth import get_current_user, assert_job_owner
    current_user = get_current_user(authorization)
    conn = get_connection()

    try:
        assert_job_owner(conn, job_id, current_user)
        job = conn.execute(
            "SELECT * FROM jobs WHERE id=?",
            (job_id,)
        ).fetchone()

        if not job:
            raise HTTPException(404, "Documento inexistente.")

        acc_type = job["account_type"] if "account_type" in job.keys() and job["account_type"] else "PAYABLE"

        # Carrega apenas transações com saldo em aberto para performance máxima
        transactions = [
            dict(r) for r in conn.execute(
                """
                SELECT * FROM transactions 
                WHERE job_id=? 
                  AND CAST(remaining_amount AS REAL) > 0
                  AND is_duplicate = 0 
                  AND is_reversal = 0
                  AND status NOT IN ('DIVERGENCIA_CENTAVOS', 'CENT_DIFFERENCE', 'CONCILIADO', 'ESTORNO')
                """,
                (job_id,)
            )
        ]

        items = build_suggestions_v5(
            transactions,
            account_type=acc_type,
            stage=stage,
            limit=limit,
            offset=offset
        )

        stage_labels = {
            1: "Compatíveis Exatos (Mesma NF e Valor)",
            2: "Equivalência Fiscal (Mesma Raiz/Ano Fiscal)",
            3: "Baixas Parciais (Mesma NF com Saldo Residual)",
            4: "Mesmo Fornecedor/Cliente e Valor (NFs Diferentes)",
            5: "Outras Divergências e Baixa Evidência"
        }

        progress_pct = (
            20 if stage == 1 else
            40 if stage == 2 else
            60 if stage == 3 else
            80 if stage == 4 else
            100 if stage == 5 else
            100
        )

        return {
            "stage": stage,
            "stage_label": stage_labels.get(stage, "Todas as sugestões"),
            "progress_pct": progress_pct,
            "is_complete": stage is None or stage >= 5,
            "items": items,
            "total": len(items),
            "compatible": sum(
                s["category"] == "COMPATIVEL"
                for s in items
            ),
            "divergences": sum(
                s["category"] == "DIVERGENCIA_NF"
                for s in items
            ),
            "partial": sum(
                s["category"] == "PARCIAL"
                for s in items
            ),
            "ambiguous": sum(
                s["ambiguous"] for s in items
            ),
            "batch_eligible": sum(
                s["batch_eligible"] for s in items
            )
        }

    finally:
        conn.close()



# CONCILIA_V5_OPENING_API

from pydantic import BaseModel, Field
from decimal import Decimal


class OpeningApprovalV5(BaseModel):

    opening_index: int = Field(ge=0)
    payment_trans_id: str
    opening_hash: str
    expected_opening: Decimal = Field(gt=0)
    expected_payment: Decimal = Field(gt=0)
    confirm_review: StrictBool = False
    manual: StrictBool = False


@router.get("/reconciliation/{job_id}/opening-suggestions")
def get_opening_suggestions_v5(job_id: str, authorization: Optional[str] = Header(None)):
    from app.auth import get_current_user, assert_job_owner
    current_user = get_current_user(authorization)

    from app.engine.opening_storage_v5 import (
        opening_suggestions,
        opening_state
    )

    conn = get_connection()

    try:
        assert_job_owner(conn, job_id, current_user)
        conn.execute("BEGIN")

        job = conn.execute(
            "SELECT * FROM jobs WHERE id=?",
            (job_id,)
        ).fetchone()

        if not job:
            raise HTTPException(
                404, "Documento inexistente."
            )

        original, rows, links = opening_state(
            conn, job_id
        )

        items = opening_suggestions(
            conn, job_id
        )

        return {
            "opening_attached": original is not None,
            "items": items,
            "total": len(items),
            "eligible": sum(
                s["automatic_eligible"] for s in items
            ),
            "ambiguous": sum(
                s["ambiguous"] for s in items
            ),
            "partial": sum(
                s["category"] == "PARCIAL" for s in items
            ),
            "approved_count": len(links),
            "approved_amount": str(sum(
                (money(r["amount"]) for r in links),
                Decimal("0.00")
            )),
            "opening_rows": rows
        }

    except ValueError as exc:

        raise HTTPException(409, str(exc))

    finally:

        conn.close()


@router.post("/reconciliation/{job_id}/opening-approve")
def approve_opening_v5(
    job_id: str,
    payload: OpeningApprovalV5,
    authorization: Optional[str] = Header(None)
):
    from app.auth import get_current_user, assert_job_owner
    current_user = get_current_user(authorization)
    if payload.manual and not payload.confirm_review:
        raise HTTPException(422, "Confirme a revisão da baixa manual.")

    import logging

    from app.engine.opening_storage_v5 import (
        register_opening_match
    )

    conn = get_connection()

    try:
        assert_job_owner(conn, job_id, current_user)
        job = lock_reconciliation_job(conn, job_id)

        if not job:

            raise HTTPException(
                404, "Documento inexistente."
            )

        before = current_composition(
            conn, dict(job)
        )

        if not before["valid"]:

            raise HTTPException(
                409,
                "Composicao inconsistente antes da baixa."
            )

        result = register_opening_match(
            conn,
            job_id,
            payload.opening_index,
            payload.payment_trans_id,
            payload.opening_hash,
            payload.expected_opening,
            payload.expected_payment,
            allow_review=payload.confirm_review,
            manual=payload.manual,
        )

        after = current_composition(
            conn, dict(job)
        )

        if (
            not after["valid"]
            or money(before["total"]) != money(after["total"])
            or money(before["opening_difference"])
                != money(after["opening_difference"])
        ):

            raise HTTPException(
                409,
                "Baixa bloqueada por inconsistencia contabil."
            )

        conn.commit()

        return {
            **result,
            "composition_total": after["total"],
            "composition_difference": after["difference"],
            "opening_difference": after["opening_difference"],
            "refresh_required": True
        }

    except HTTPException:

        conn.rollback()
        raise

    except ValueError as exc:

        conn.rollback()
        raise HTTPException(409, str(exc))

    except Exception:

        conn.rollback()

        logging.exception(
            "Falha na aprovacao do saldo anterior"
        )

        raise HTTPException(
            500,
            "Nao foi possivel registrar a baixa. "
            "Nenhum valor foi alterado."
        )

    finally:

        conn.close()



# CONCILIA_V5_UNDO_API

from typing import Literal
from pydantic import BaseModel, Field


class UndoMatchV5Request(BaseModel):

    match_id: str = Field(min_length=1)
    origin: Literal["CURRENT", "OPENING"]
    reason: str = Field(min_length=3, max_length=1000)
    confirm: StrictBool = False


@router.post("/reconciliation/{job_id}/undo-match")
def undo_match_v5(job_id: str, payload: UndoMatchV5Request, authorization: Optional[str] = Header(None)):
    from app.auth import get_current_user, assert_job_owner
    current_user = get_current_user(authorization)

    import logging

    from app.engine.undo_v5 import undo_match

    if not payload.confirm:
        raise HTTPException(
            400,
            "Confirme expressamente o desfazimento."
        )

    if len(payload.reason.strip()) < 3:
        raise HTTPException(
            400,
            "Informe o motivo do desfazimento."
        )

    conn = get_connection()

    try:
        assert_job_owner(conn, job_id, current_user)
        conn.execute("BEGIN IMMEDIATE")

        job = conn.execute(
            "SELECT * FROM jobs WHERE id=?",
            (job_id,)
        ).fetchone()

        if not job:
            raise HTTPException(
                404,
                "Documento inexistente."
            )

        before = current_composition(
            conn, dict(job)
        )

        target_rec = (
            conn.execute(
                "SELECT match_type FROM reconciliations WHERE job_id=? AND id=?",
                (job_id, payload.match_id),
            ).fetchone()
            if payload.origin == "CURRENT"
            else None
        )
        is_cent_undo = bool(target_rec and dict(target_rec).get("match_type") == "CENT_DIFFERENCE")

        if not before["valid"] and not is_cent_undo:
            raise HTTPException(
                409,
                "Composicao inconsistente antes do desfazimento."
            )

        result = undo_match(
            conn,
            job_id,
            payload.match_id,
            payload.origin,
            payload.reason
        )

        after = current_composition(
            conn, dict(job)
        )

        if not after["valid"] and not is_cent_undo:
            raise HTTPException(
                409,
                "Desfazimento bloqueado: composicao divergente."
            )

        if not is_cent_undo and money(before["total"]) != money(after["total"]):
            raise HTTPException(
                409,
                "Desfazimento alteraria o saldo contabil."
            )

        if (
            money(before["opening_difference"])
            != money(after["opening_difference"])
        ):
            raise HTTPException(
                409,
                "Diferenca do saldo anterior alterada."
            )

        if conn.execute(
            "PRAGMA foreign_key_check"
        ).fetchone():

            raise HTTPException(
                409,
                "Inconsistencia nos vinculos do banco."
            )

        conn.commit()

        return {
            **result,
            "composition_total": after["total"],
            "composition_difference": after["difference"],
            "opening_difference": after["opening_difference"],
            "composition_valid": after["valid"],
            "refresh_required": True
        }

    except HTTPException:

        conn.rollback()
        raise

    except ValueError as exc:

        conn.rollback()

        raise HTTPException(
            409,
            str(exc)
        )

    except Exception:

        conn.rollback()

        logging.exception(
            "Falha no desfazimento V5"
        )

        raise HTTPException(
            500,
            "Nao foi possivel desfazer a baixa. "
            "A operacao nao foi confirmada."
        )

    finally:

        conn.close()


@router.get("/reconciliation/{job_id}/undo-history")
def get_undo_history_v5(job_id: str, authorization: Optional[str] = Header(None)):
    from app.auth import get_current_user, assert_job_owner
    current_user = get_current_user(authorization)

    import json

    conn = get_connection()

    try:
        assert_job_owner(conn, job_id, current_user)
        job = conn.execute(
            "SELECT id FROM jobs WHERE id=?",
            (job_id,)
        ).fetchone()

        if not job:
            raise HTTPException(
                404,
                "Documento inexistente."
            )

        items = []

        for row in conn.execute(
            """
            SELECT id, action, details, timestamp
            FROM audit_logs
            WHERE job_id=?
            AND action='UNDO_MATCH_V5'
            ORDER BY timestamp DESC, id DESC
            """,
            (job_id,)
        ):

            item = dict(row)

            try:
                item["details"] = json.loads(
                    item["details"]
                )
            except (TypeError, ValueError):
                pass

            items.append(item)

        return {
            "total": len(items),
            "items": items
        }

    finally:

        conn.close()



# CONCILIA_V5_IMPORT_PREVIEW_API_29D31

@router.post("/import/preview")
def import_preview_v5(
    file: UploadFile = File(...),
    header_row: Optional[int] = Form(None)
):
    from app.operations_security_v5 import validate_uploaded_file_v5
    validate_uploaded_file_v5(file)
    from app.engine.import_preview_v5 import (
        preview_upload_v5
    )

    try:
        return preview_upload_v5(
            file, header_row
        )

    except HTTPException:
        raise

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc)
        )

    finally:
        file.file.close()


@router.post("/import/validate")
def import_validate_v5(
    file: UploadFile = File(...),
    header_row: int = Form(...),
    mapping_json: str = Form(...)
):
    from app.operations_security_v5 import validate_uploaded_file_v5
    validate_uploaded_file_v5(file)
    from app.engine.import_preview_v5 import (
        validate_upload_v5
    )

    try:
        mapping = json.loads(mapping_json)

        if not isinstance(mapping, dict):
            raise ValueError("Mapeamento invalido.")

        return validate_upload_v5(
            file, header_row, mapping
        )

    except HTTPException:
        raise

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc)
        )

    finally:
        file.file.close()


# ==============================================================================
# CONCILIA_AI - CONCILIAÇÃO BANCÁRIA & CONVERSÃO DE EXTRATO BANCÁRIO
# ==============================================================================

@router.post("/bank/convert-pdf-to-excel-batch")
async def convert_bank_pdfs_batch_to_excel_endpoint(
    files: List[UploadFile] = File(...)
):
    """
    Converte múltiplos extratos bancários (PDF, Excel ou CSV) de uma vez em um único Excel
    com aba 'Resumo' + 1 aba estruturada por arquivo.
    """
    from app.engine.bank_extractor import (
        parse_bank_statement_file,
        convert_multiple_bank_statements_to_excel,
    )
    import tempfile

    allowed = (".pdf", ".xls", ".xlsx", ".csv")
    tmp_paths: List[str] = []
    parsed_items: List[Tuple[str, Dict[str, Any]]] = []
    try:
        for uf in files:
            if not uf or not uf.filename:
                continue
            suffix = Path(uf.filename).suffix.lower()
            if suffix not in allowed:
                raise HTTPException(
                    400,
                    f"Arquivo '{uf.filename}' não suportado. Envie PDF, Excel (.xlsx, .xls) ou CSV."
                )
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp_in:
                tmp_in.write(await uf.read())
                tmp_paths.append(tmp_in.name)
                parsed = parse_bank_statement_file(tmp_in.name)
                parsed_items.append((uf.filename, parsed))

        if not parsed_items:
            raise HTTPException(400, "Envie ao menos um extrato para converter.")

        out_filename = f"Extratos_Convertidos_Lote_{len(parsed_items)}_arquivos.xlsx"
        EXPORT_DIR.mkdir(parents=True, exist_ok=True)
        out_path = EXPORT_DIR / f"{uuid.uuid4()}_{out_filename}"
        convert_multiple_bank_statements_to_excel(parsed_items, str(out_path))

        return FileResponse(
            path=str(out_path),
            filename=out_filename,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"Erro ao converter extratos em lote: {str(exc)}")
    finally:
        for tp in tmp_paths:
            try:
                os.remove(tp)
            except OSError:
                pass


@router.post("/bank/convert-pdf-to-excel")
async def convert_bank_pdf_to_excel_endpoint(
    file: UploadFile = File(...)
):
    """
    Converte um extrato bancário em PDF ou Excel para a planilha estruturada:
    Data | Lançamento | Razão Social | CNPJ/CPF | Valor (R$) | Saldo (R$)
    """
    from app.engine.bank_extractor import parse_bank_statement_file, convert_bank_statement_to_excel
    import tempfile

    suffix = Path(file.filename or "extrato.pdf").suffix.lower()
    if suffix not in (".pdf", ".xls", ".xlsx", ".csv"):
        raise HTTPException(400, "Formato não suportado. Envie um extrato em PDF, Excel (.xlsx, .xls) ou CSV.")

    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp_in:
        content = await file.read()
        tmp_in.write(content)
        tmp_in_path = tmp_in.name

    try:
        parsed = parse_bank_statement_file(tmp_in_path)
        base_name = Path(file.filename or "extrato").stem
        safe_base = re.sub(r"[^A-Za-z0-9_-]", "_", base_name)[:50]
        out_filename = f"Extrato_{safe_base}_Estruturado.xlsx"
        out_path = EXPORT_DIR / f"{uuid.uuid4()}_{out_filename}"

        EXPORT_DIR.mkdir(parents=True, exist_ok=True)
        convert_bank_statement_to_excel(parsed, str(out_path))

        return FileResponse(
            path=str(out_path),
            filename=out_filename,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"Erro ao processar extrato bancário: {str(exc)}")
    finally:
        try:
            os.remove(tmp_in_path)
        except OSError:
            pass


@router.post("/bank/reconcile")
async def bank_reconcile_endpoint(
    statement_file: UploadFile = File(...),
    ledger_file: Optional[UploadFile] = File(None),
    job_id: Optional[str] = Form(None),
    account_code: Optional[str] = Form("1.1.1.02.000003 – Banco"),
    company_name: Optional[str] = Form(None),
    group_ledger_entries: bool = Form(True),
    authorization: Optional[str] = Header(None)
):
    """
    Realiza a conferência do extrato bancário com o razão contábil da conta bancária:
    1. Conferência dos saldos (Inicial, Final, Diferença)
    2. Conferência das movimentações (1:1, N:1, 1:N)
    3. Pontos de atenção contábil e recomendações
    4. Posição final e laudo de conciliação
    """
    from app.auth import get_current_user, assert_job_owner
    auth_u = get_current_user(authorization)
    b_user_id = auth_u["id"]

    from app.engine.bank_extractor import parse_bank_statement_file
    from app.engine.bank_reconciler import run_bank_reconciliation
    import tempfile

    conn = None
    try:
        # 1. Process Bank Statement
        st_suffix = Path(statement_file.filename or "statement.pdf").suffix.lower()
        if st_suffix not in (".pdf", ".xls", ".xlsx", ".csv"):
            raise HTTPException(400, "Formato do extrato não suportado. Envie PDF, Excel ou CSV.")

        with tempfile.NamedTemporaryFile(delete=False, suffix=st_suffix) as tmp_st:
            tmp_st.write(await statement_file.read())
            tmp_st_path = tmp_st.name

        try:
            parsed_statement = parse_bank_statement_file(tmp_st_path)
        finally:
            try:
                os.remove(tmp_st_path)
            except OSError:
                pass

        # 2. Process or Load Ledger
        conn = get_connection()
        ledger_txs = []
        led_init = Decimal("0.00")
        led_final = Decimal("0.00")
        comp_name = company_name or parsed_statement.get("company_name") or "EMPRESA"
        acc_code = account_code or "1.1.1.02.000003"
        led_filename = ""

        if job_id:
            assert_job_owner(conn, job_id, auth_u)
            job = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if not job:
                raise HTTPException(404, "Razão contábil informado não encontrado.")
            led_init = Decimal(str(job["initial_balance"] or "0.00"))
            led_final = Decimal(str(job["final_reported_balance"] or "0.00"))
            comp_name = company_name or job["company_name"] or comp_name
            acc_code = account_code or job["account_code"] or acc_code
            led_filename = job["filename"]

            tx_rows = conn.execute("SELECT * FROM transactions WHERE job_id = ? ORDER BY row_index", (job_id,)).fetchall()
            for r in tx_rows:
                ledger_txs.append({
                    "id": r["id"],
                    "trans_date": r["trans_date"],
                    "history": r["history"],
                    "trans_type": r["trans_type"],
                    "amount": Decimal(str(r["amount"])),
                    "extracted_supplier": r["extracted_supplier"],
                    "extracted_nf": r["extracted_nf"]
                })
        elif ledger_file and ledger_file.filename:
            led_suffix = Path(ledger_file.filename).suffix.lower()
            with tempfile.NamedTemporaryFile(delete=False, suffix=led_suffix) as tmp_led:
                tmp_led.write(await ledger_file.read())
                tmp_led_path = tmp_led.name

            try:
                from app.engine.parser import parse_accounting_ledger
                parsed_ledger = parse_accounting_ledger(tmp_led_path)
                meta = parsed_ledger["metadata"]
                comp_name = company_name or meta.get("company_name") or comp_name
                acc_code = account_code or meta.get("account_code") or acc_code
                led_init = Decimal(str(meta.get("initial_balance") or "0.00"))
                led_final = Decimal(str(meta.get("final_reported_balance") or "0.00"))
                ledger_txs = parsed_ledger["transactions"]
                led_filename = ledger_file.filename
            finally:
                try:
                    os.remove(tmp_led_path)
                except OSError:
                    pass
        else:
            # Fallback: calculate ledger position directly from statement if comparing internal consistency
            led_init = parsed_statement.get("initial_balance", Decimal("0.00"))
            led_final = parsed_statement.get("final_balance", Decimal("0.00"))

        # 3. Run Bank Reconciliation Engine
        result = run_bank_reconciliation(
            bank_statement=parsed_statement,
            ledger_transactions=ledger_txs,
            ledger_initial_balance=led_init,
            ledger_final_balance=led_final,
            account_code=acc_code,
            company_name=comp_name,
            group_ledger_entries=group_ledger_entries,
        )

        # 4. Save into Database
        reconcile_id = result["id"]
        now_iso = datetime.now().isoformat()
        status_str = (
            result.get("final_position", {}).get("status")
            or result.get("posicao_final", {}).get("status")
            or "CONCILIADO"
        )

        from datetime import timedelta as _td
        bank_expires_iso = _fmt_utc_iso(_utc_now() + _td(days=DEFAULT_BALANCE_SHEET_MAP_TTL_DAYS))

        with conn:
            conn.execute("""
                INSERT INTO bank_reconciliations (
                    id, job_id, user_id, company_name, bank_name, account_code, period,
                    statement_filename, ledger_filename, status, result_json, created_at,
                    expires_at, extensions_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                reconcile_id,
                job_id,
                b_user_id,
                result.get("company_name", comp_name),
                result.get("bank_name", "Banco"),
                result.get("account_code", acc_code),
                result.get("period", ""),
                statement_file.filename or "extrato.pdf",
                led_filename or "razao.xlsx",
                status_str,
                json.dumps(result, default=str, ensure_ascii=False),
                now_iso,
                bank_expires_iso,
                0
            ))

        return result
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Falha no processamento da conciliação bancária: {str(exc)}"
        )
    finally:
        if conn is not None:
            conn.close()


@router.get("/bank/reconciliations")
def list_bank_reconciliations(authorization: Optional[str] = Header(None)):
    from app.auth import get_current_user
    from datetime import timedelta as _td
    auth_u = get_current_user(authorization)
    now_dt = _utc_now()
    now_iso = _fmt_utc_iso(now_dt)
    default_exp_iso = _fmt_utc_iso(now_dt + _td(days=DEFAULT_BALANCE_SHEET_MAP_TTL_DAYS))
    conn = get_connection()
    try:
        try:
            has_null = conn.execute(
                "SELECT 1 FROM bank_reconciliations WHERE expires_at IS NULL OR expires_at = '' LIMIT 1"
            ).fetchone()
            if has_null:
                with conn:
                    conn.execute(
                        "UPDATE bank_reconciliations SET expires_at = ? WHERE (expires_at IS NULL OR expires_at = '')",
                        (default_exp_iso,),
                    )
            has_expired = conn.execute(
                "SELECT 1 FROM bank_reconciliations WHERE expires_at IS NOT NULL AND expires_at <> '' AND expires_at <= ? LIMIT 1",
                (now_iso,),
            ).fetchone()
            if has_expired:
                with conn:
                    conn.execute(
                        "DELETE FROM bank_reconciliations WHERE expires_at IS NOT NULL AND expires_at <> '' AND expires_at <= ?",
                        (now_iso,),
                    )
        except Exception:
            pass
        rows = conn.execute("""
            SELECT id, job_id, user_id, company_name, bank_name, account_code, period,
                   statement_filename, ledger_filename, status, created_at,
                   expires_at, extensions_count
            FROM bank_reconciliations
            WHERE user_id = ? AND (expires_at IS NULL OR expires_at = '' OR expires_at > ?)
            ORDER BY created_at DESC
            LIMIT 50
        """, (auth_u["id"], now_iso)).fetchall()
        return [_enrich_retention_fields(dict(r), now_dt) for r in rows]
    finally:
        conn.close()


@router.post("/bank/reconciliations/{reconcile_id}/extend")
def extend_bank_reconciliation_endpoint(
    reconcile_id: str,
    body: Optional[Dict[str, Any]] = None,
    authorization: Optional[str] = Header(None),
):
    """Prorroga o prazo de retenção de uma Conciliação Bancária salva (padrão +3 dias)."""
    from app.auth import get_current_user
    from datetime import timedelta as _td
    auth_u = get_current_user(authorization)
    now_dt = _utc_now()

    req_days = DEFAULT_BALANCE_SHEET_MAP_TTL_DAYS
    if body and body.get("days") is not None:
        try:
            req_days = max(1, min(30, int(body.get("days"))))
        except (ValueError, TypeError):
            req_days = DEFAULT_BALANCE_SHEET_MAP_TTL_DAYS

    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM bank_reconciliations WHERE id = ?", (reconcile_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Conciliação bancária não encontrada ou já expirada.")
        if row["user_id"] != auth_u["id"]:
            raise HTTPException(403, "Acesso negado: esta conciliação pertence a outro usuário.")
        cur_exp_raw = row["expires_at"] if "expires_at" in row.keys() else None
        cur_exp = _parse_utc_iso(cur_exp_raw) if cur_exp_raw else now_dt
        base_dt = cur_exp if cur_exp > now_dt else now_dt
        new_exp_iso = _fmt_utc_iso(base_dt + _td(days=req_days))
        cur_ext = int(row["extensions_count"] or 0) if "extensions_count" in row.keys() else 0
        new_ext = cur_ext + 1

        with conn:
            conn.execute(
                "UPDATE bank_reconciliations SET expires_at = ?, extensions_count = ? WHERE id = ? AND user_id = ?",
                (new_exp_iso, new_ext, reconcile_id, auth_u["id"]),
            )
        updated = conn.execute(
            """
            SELECT id, job_id, user_id, company_name, bank_name, account_code, period,
                   statement_filename, ledger_filename, status, created_at,
                   expires_at, extensions_count
            FROM bank_reconciliations WHERE id = ?
            """,
            (reconcile_id,),
        ).fetchone()
        return {
            **_enrich_retention_fields(dict(updated), now_dt),
            "extended_days": req_days,
        }
    finally:
        conn.close()


@router.delete("/bank/reconciliations/{reconcile_id}")
def delete_bank_reconciliation_endpoint(
    reconcile_id: str,
    authorization: Optional[str] = Header(None),
):
    """Remove uma Conciliação Bancária salva do usuário."""
    from app.auth import get_current_user
    auth_u = get_current_user(authorization)
    conn = get_connection()
    try:
        row = conn.execute("SELECT id, user_id FROM bank_reconciliations WHERE id = ?", (reconcile_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Conciliação bancária não encontrada.")
        if row["user_id"] != auth_u["id"]:
            raise HTTPException(403, "Acesso negado: esta conciliação pertence a outro usuário.")
        with conn:
            conn.execute("DELETE FROM bank_reconciliations WHERE id = ? AND user_id = ?", (reconcile_id, auth_u["id"]))
        return {"success": True, "deleted_id": reconcile_id}
    finally:
        conn.close()


@router.get("/bank/reconcile/{reconcile_id}")
def get_bank_reconciliation(reconcile_id: str, authorization: Optional[str] = Header(None)):
    from app.auth import get_current_user
    auth_u = get_current_user(authorization)
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM bank_reconciliations WHERE id = ?", (reconcile_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Conciliação bancária não encontrada.")
        if row["user_id"] != auth_u["id"]:
            raise HTTPException(403, "Acesso negado: esta conciliação pertence a outro usuário.")
        return json.loads(row["result_json"])
    finally:
        conn.close()


@router.get("/bank/export-excel/{reconcile_id}")
def export_bank_reconciliation_excel_endpoint(
    reconcile_id: str,
    token: Optional[str] = Query(None),
    authorization: Optional[str] = Header(None)
):
    from app.auth import get_current_user_or_token
    auth_u = get_current_user_or_token(authorization, token)
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM bank_reconciliations WHERE id = ?", (reconcile_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Conciliação bancária não encontrada.")
        if row["user_id"] != auth_u["id"]:
            raise HTTPException(403, "Acesso negado: esta conciliação pertence a outro usuário.")
        result_json_str = row["result_json"]
    finally:
        conn.close()

    from app.engine.bank_reconciler import export_bank_reconciliation_to_excel
    data = json.loads(result_json_str)
    out_filename = f"Conciliacao_Bancaria_{data.get('company_name', 'Empresa')[:30]}_{reconcile_id[:8]}.xlsx"
    out_filename = re.sub(r"[^A-Za-z0-9_.-]", "_", out_filename)
    out_path = EXPORT_DIR / out_filename

    export_bank_reconciliation_to_excel(data, str(out_path))

    return FileResponse(
        path=str(out_path),
        filename=out_filename,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )


# ==============================================================================
# EMPRESAS ESPECÍFICAS — CONCILIAÇÃO BANCÁRIA (EX.: ELYON)
# ==============================================================================

@router.post("/bank/companies/elyon/process")
async def bank_company_elyon_process_endpoint(
    workbook_file: Optional[UploadFile] = File(None),
    pagos_file: Optional[UploadFile] = File(None),
    recebidos_file: Optional[UploadFile] = File(None),
    extrato_file: Optional[UploadFile] = File(None),
    extrato_files: Optional[List[UploadFile]] = File(None),
    bank_filter: Optional[str] = Form(None),
):
    """
    Executa a regra específica da ELYON (equivalente à macro RelatorioConferenciaUnificado):
    - Modo 1 arquivo: recebe `workbook_file` (.xlsm/.xlsx/.xls) com abas Pagos, Recebidos e Extrato.
    - Modo 3 arquivos: recebe `pagos_file`, `recebidos_file` e (opcional) `extrato_file`.
    - `bank_filter` (opcional): nome do banco da coluna N ('Banco') para filtrar Pagos e Recebidos
      ou 'ALL' para consolidar todos os bancos. Quando há mais de 1 banco e nenhum foi escolhido,
      retorna `needs_bank_selection=True` junto com `available_banks`.
    """
    import tempfile
    from app.engine.elyon_processor import process_elyon_workbook, process_elyon_separate_files

    tmp_paths: List[str] = []

    async def save_temp(uf: Optional[UploadFile], default_ext: str = ".xlsx") -> Optional[str]:
        if uf is None or not uf.filename:
            return None
        suf = Path(uf.filename).suffix.lower() or default_ext
        with tempfile.NamedTemporaryFile(delete=False, suffix=suf) as tf:
            tf.write(await uf.read())
            tmp_paths.append(tf.name)
            return tf.name

    try:
        if workbook_file is not None and workbook_file.filename:
            wb_path = await save_temp(workbook_file, ".xlsm")
            if not wb_path:
                raise HTTPException(400, "Selecione a planilha ELYON (.xlsm, .xlsx ou .xls).")
            return process_elyon_workbook(wb_path, bank_filter=bank_filter)

        p_path = await save_temp(pagos_file)
        r_path = await save_temp(recebidos_file)
        e_paths: List[str] = []
        if extrato_file is not None and extrato_file.filename:
            ep = await save_temp(extrato_file)
            if ep:
                e_paths.append(ep)
        if extrato_files:
            for ef in extrato_files:
                if ef is not None and ef.filename:
                    ep = await save_temp(ef)
                    if ep:
                        e_paths.append(ep)

        if not any((p_path, r_path, e_paths)):
            raise HTTPException(
                400,
                "Envie a planilha unificada (.xlsm/.xlsx) ou os arquivos separados (Pagos, Recebidos e Extrato)."
            )
        return process_elyon_separate_files(
            pagos_path=p_path,
            recebidos_path=r_path,
            extrato_paths=e_paths or None,
            bank_filter=bank_filter,
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"Erro ao processar arquivos ELYON: {str(exc)}")
    finally:
        for tp in tmp_paths:
            try:
                os.remove(tp)
            except OSError:
                pass


@router.post("/bank/companies/elyon/export-excel")
async def bank_company_elyon_export_excel_endpoint(
    payload: Dict[str, Any]
):
    """Exporta o resultado processado da ELYON (abas Conferencia e Relatório) em Excel (.xlsx)."""
    from app.engine.elyon_processor import export_elyon_to_excel, export_divergences_only_excel

    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    sel_bank = str(payload.get("selected_bank") or "").strip()
    bank_slug = ""
    if sel_bank and sel_bank.upper() != "ALL":
        bank_slug = "_" + re.sub(r"[^A-Za-z0-9_-]+", "_", sel_bank).strip("_")[:35]
    only_div = bool(payload.get("only_divergences"))
    out_filename = (
        f"ELYON{bank_slug}_Divergencias_{uuid.uuid4().hex[:6]}.xlsx"
        if only_div
        else f"ELYON{bank_slug}_Relatorio_Conferencia_{uuid.uuid4().hex[:6]}.xlsx"
    )
    out_path = EXPORT_DIR / out_filename

    try:
        if only_div:
            export_divergences_only_excel(payload, str(out_path), right_label="Relatório")
        else:
            export_elyon_to_excel(payload, str(out_path))
        return FileResponse(
            path=str(out_path),
            filename=out_filename,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    except Exception as exc:
        raise HTTPException(500, f"Erro ao exportar planilha ELYON: {str(exc)}")


@router.post("/bank/companies/associacoes/process")
async def bank_company_associacoes_process_endpoint(
    files: List[UploadFile] = File(...),
    extrato_file: Optional[UploadFile] = File(None),
    extrato_files: Optional[List[UploadFile]] = File(None),
):
    """
    Executa a rotina específica de ASSOCIAÇÕES E CONDOMÍNIO (equivalente às macros
    ConsolidarMultiplosArquivos + TransformarConsolidado):
    - Consolida múltiplos arquivos Excel/CSV (todas as abas) em `Consolidado`
    - Transforma em `Transformado` (`DATA`, `HISTÓRICO`, `VALOR`), prefixando
      `PAGAMENTO ` (crédito -> negativo) e `RECEBIMENTO ` (débito -> positivo).
    - Opcionalmente confere os totais diários contra um ou mais extratos (`extrato_files` / `extrato_file`).
    """
    import tempfile
    from app.engine.associacoes_processor import process_associacoes_files

    allowed_exts = (".xlsx", ".xls", ".xlsm", ".csv")
    allowed_extrato_exts = (".xlsx", ".xls", ".xlsm", ".csv", ".pdf")
    incoming_extratos: List[UploadFile] = []
    if extrato_file and extrato_file.filename:
        incoming_extratos.append(extrato_file)
    if extrato_files:
        for ef in extrato_files:
            if ef and ef.filename:
                incoming_extratos.append(ef)

    tmp_specs: List[Tuple[str, str]] = []
    tmp_extratos: List[str] = []
    try:
        for uf in files:
            if not uf or not uf.filename:
                continue
            suf = Path(uf.filename).suffix.lower()
            if suf not in allowed_exts:
                raise HTTPException(
                    400,
                    f"Arquivo '{uf.filename}' com formato não suportado. Envie planilhas Excel (.xlsx, .xls, .xlsm) ou CSV."
                )
            with tempfile.NamedTemporaryFile(delete=False, suffix=suf) as tf:
                tf.write(await uf.read())
                tmp_specs.append((tf.name, uf.filename))

        if not tmp_specs:
            raise HTTPException(400, "Envie ao menos um arquivo de extrato para consolidar e transformar.")

        for ef in incoming_extratos:
            ext_suf = Path(ef.filename).suffix.lower()
            if ext_suf not in allowed_extrato_exts:
                raise HTTPException(
                    400,
                    f"Extrato '{ef.filename}' com formato não suportado. Envie PDF, Excel (.xlsx, .xls, .xlsm) ou CSV."
                )
            with tempfile.NamedTemporaryFile(delete=False, suffix=ext_suf) as tf_ext:
                tf_ext.write(await ef.read())
                tmp_extratos.append(tf_ext.name)

        return process_associacoes_files(tmp_specs, extrato_paths=tmp_extratos or None)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"Erro ao processar arquivos de Associações e Condomínio: {str(exc)}")
    finally:
        for tp, _ in tmp_specs:
            try:
                os.remove(tp)
            except OSError:
                pass
        for ep in tmp_extratos:
            try:
                os.remove(ep)
            except OSError:
                pass


@router.post("/bank/companies/associacoes/export-excel")
async def bank_company_associacoes_export_excel_endpoint(
    payload: Dict[str, Any]
):
    """Exporta o resultado consolidado e transformado de Associações e Condomínio (.xlsx)."""
    from app.engine.associacoes_processor import export_associacoes_to_excel
    from app.engine.elyon_processor import export_divergences_only_excel

    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    only_div = bool(payload.get("only_divergences"))
    out_filename = (
        f"Associacoes_Divergencias_{uuid.uuid4().hex[:6]}.xlsx"
        if only_div
        else f"Associacoes_Condominio_Transformado_{uuid.uuid4().hex[:6]}.xlsx"
    )
    out_path = EXPORT_DIR / out_filename

    try:
        if only_div:
            export_divergences_only_excel(payload, str(out_path), right_label="Transformado")
        else:
            export_associacoes_to_excel(payload, str(out_path))
        return FileResponse(
            path=str(out_path),
            filename=out_filename,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    except Exception as exc:
        raise HTTPException(500, f"Erro ao exportar planilha de Associações e Condomínio: {str(exc)}")


@router.post("/bank/companies/condominio/process")
async def bank_company_condominio_process_endpoint(
    consolidated_file: UploadFile = File(...),
    extrato_files: List[UploadFile] = File(...),
    condo_names: Optional[str] = Form(None),
):
    """
    Executa a rotina CONDOMÍNIO:
    - Recebe 1 Relatório Consolidado (.xls, .xlsx, .xlsm, .csv)
    - Recebe múltiplos extratos individuais (1 por condomínio: .pdf, .xlsx, .xls, .xlsm, .csv)
    - Procura cada movimentação de cada extrato no relatório consolidado,
      separando por condomínio (aba) o que foi encontrado e apontando o que consta
      no extrato mas não foi encontrado no consolidado.
    """
    import json
    import tempfile
    from app.engine.condominio_processor import process_condominio_reconciliation

    allowed_cons_exts = (".xlsx", ".xls", ".xlsm", ".csv")
    allowed_ext_exts = (".xlsx", ".xls", ".xlsm", ".csv", ".pdf")

    parsed_names: List[Optional[str]] = []
    if condo_names:
        try:
            raw = json.loads(condo_names)
            if isinstance(raw, list):
                parsed_names = [str(x).strip() if x is not None else None for x in raw]
        except Exception:
            parsed_names = []

    tmp_cons: Optional[str] = None
    tmp_extratos: List[Tuple[str, str, Optional[str]]] = []
    try:
        if not consolidated_file or not consolidated_file.filename:
            raise HTTPException(400, "Envie o arquivo de Relatório Consolidado.")
        cons_suf = Path(consolidated_file.filename).suffix.lower()
        if cons_suf not in allowed_cons_exts:
            raise HTTPException(
                400,
                f"Relatório Consolidado '{consolidated_file.filename}' com formato não suportado. "
                "Envie Excel (.xlsx, .xls, .xlsm) ou CSV."
            )
        with tempfile.NamedTemporaryFile(delete=False, suffix=cons_suf) as tf_cons:
            tf_cons.write(await consolidated_file.read())
            tmp_cons = tf_cons.name

        for idx, uf in enumerate(extrato_files):
            if not uf or not uf.filename:
                continue
            ext_suf = Path(uf.filename).suffix.lower()
            if ext_suf not in allowed_ext_exts:
                raise HTTPException(
                    400,
                    f"Extrato '{uf.filename}' com formato não suportado. Envie PDF, Excel (.xlsx, .xls, .xlsm) ou CSV."
                )
            with tempfile.NamedTemporaryFile(delete=False, suffix=ext_suf) as tf_ext:
                tf_ext.write(await uf.read())
                cname = parsed_names[idx] if idx < len(parsed_names) else None
                tmp_extratos.append((tf_ext.name, uf.filename, cname))

        if not tmp_extratos:
            raise HTTPException(400, "Anexe ao menos um extrato bancário de condomínio.")

        return process_condominio_reconciliation(
            tmp_cons,
            consolidated_file.filename,
            tmp_extratos,
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"Erro ao processar conciliação de Condomínio: {str(exc)}")
    finally:
        if tmp_cons:
            try:
                os.remove(tmp_cons)
            except OSError:
                pass
        for tp, _, _ in tmp_extratos:
            try:
                os.remove(tp)
            except OSError:
                pass


@router.post("/bank/companies/condominio/export-excel")
async def bank_company_condominio_export_excel_endpoint(
    payload: Dict[str, Any]
):
    """Exporta o resultado da conciliação de Condomínio em Excel com abas separadas por condomínio (.xlsx)."""
    from app.engine.condominio_processor import export_condominio_to_excel

    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    out_filename = f"Condominios_Conciliacao_{uuid.uuid4().hex[:6]}.xlsx"
    out_path = EXPORT_DIR / out_filename

    try:
        export_condominio_to_excel(payload, str(out_path))
        return FileResponse(
            path=str(out_path),
            filename=out_filename,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    except Exception as exc:
        raise HTTPException(500, f"Erro ao exportar planilha de Condomínio: {str(exc)}")


@router.post("/bank/companies/maria-do-bolo/process")
async def bank_company_maria_do_bolo_process_endpoint(
    pdf_file: UploadFile = File(...),
    extrato_file: Optional[UploadFile] = File(None),
):
    """
    Executa a rotina MARIA DO BOLO:
    - Recebe o PDF 'Extrato de Movimentação - Sintético' (DTM)
    - Converte em DATA | HISTÓRICO (PAGAMENTO/RECEBIMENTO + Descrição + Observação) | VALOR | SALDO
    - Opcionalmente confere os totais diários contra um extrato bancário (.pdf, .xlsx, .xls, .xlsm, .csv).
    """
    import tempfile
    from app.engine.maria_do_bolo_processor import process_maria_do_bolo

    allowed_ext_exts = (".pdf", ".xlsx", ".xls", ".xlsm", ".csv")
    tmp_pdf: Optional[str] = None
    tmp_ext: Optional[str] = None
    try:
        if not pdf_file or not pdf_file.filename:
            raise HTTPException(400, "Envie o arquivo PDF do Extrato de Movimentação (Maria do Bolo).")
        pdf_suf = Path(pdf_file.filename).suffix.lower()
        if pdf_suf != ".pdf":
            raise HTTPException(400, "O relatório da Maria do Bolo deve ser enviado em formato PDF (.pdf).")
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tf_pdf:
            tf_pdf.write(await pdf_file.read())
            tmp_pdf = tf_pdf.name

        ext_filename: Optional[str] = None
        if extrato_file and extrato_file.filename:
            ext_suf = Path(extrato_file.filename).suffix.lower()
            if ext_suf not in allowed_ext_exts:
                raise HTTPException(
                    400,
                    f"Extrato '{extrato_file.filename}' com formato não suportado. Envie PDF, Excel (.xlsx, .xls, .xlsm) ou CSV."
                )
            with tempfile.NamedTemporaryFile(delete=False, suffix=ext_suf) as tf_ext:
                tf_ext.write(await extrato_file.read())
                tmp_ext = tf_ext.name
                ext_filename = extrato_file.filename

        return process_maria_do_bolo(
            tmp_pdf,
            pdf_file.filename,
            extrato_path=tmp_ext,
            extrato_filename=ext_filename,
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"Erro ao processar PDF da Maria do Bolo: {str(exc)}")
    finally:
        if tmp_pdf:
            try:
                os.remove(tmp_pdf)
            except OSError:
                pass
        if tmp_ext:
            try:
                os.remove(tmp_ext)
            except OSError:
                pass


@router.post("/bank/companies/maria-do-bolo/export-excel")
async def bank_company_maria_do_bolo_export_excel_endpoint(
    payload: Dict[str, Any]
):
    """Exporta o resultado convertido (e conferência opcional) da Maria do Bolo para Excel (.xlsx)."""
    from app.engine.maria_do_bolo_processor import export_maria_do_bolo_to_excel

    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    out_filename = f"Maria_do_Bolo_Movimentacao_{uuid.uuid4().hex[:6]}.xlsx"
    out_path = EXPORT_DIR / out_filename

    try:
        export_maria_do_bolo_to_excel(payload, str(out_path))
        return FileResponse(
            path=str(out_path),
            filename=out_filename,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    except Exception as exc:
        raise HTTPException(500, f"Erro ao exportar planilha da Maria do Bolo: {str(exc)}")


# ==============================================================================
# MÓDULO AUDITORIA
# ==============================================================================

@router.post("/audit/documents")
def audit_document_endpoint(
    file: UploadFile = File(...),
    chart: Optional[UploadFile] = File(None),
    save_history: bool = Form(False),
    authorization: Optional[str] = Header(None),
):
    from tempfile import TemporaryDirectory

    from app.api.audit_history_routes import record_audit
    from app.auth import get_current_user
    from app.engine.audit_documents import AUDIT_EXTENSIONS, AuditDocumentError, audit_document
    from app.operations_security_v5 import validate_uploaded_file_v5

    user = get_current_user(authorization)
    if Path(file.filename or "").suffix.lower() not in AUDIT_EXTENSIONS:
        raise HTTPException(400, "Envie um arquivo PDF ou Excel (.xls ou .xlsx).")
    upload = validate_uploaded_file_v5(file, allowed=AUDIT_EXTENSIONS)
    chart_upload = validate_uploaded_file_v5(chart, allowed={".xls", ".xlsx"}) if chart else None
    if upload["suffix"] == ".pdf":
        header = file.file.read(1024)
        file.file.seek(0)
        if not header.lstrip().startswith(b"%PDF-"):
            raise HTTPException(400, "Formato PDF inválido.")

    with TemporaryDirectory(prefix="concilia-auditoria-") as directory:
        path = Path(directory) / f"documento{upload['suffix']}"
        with path.open("wb") as target:
            shutil.copyfileobj(file.file, target)
        chart_path = None
        if chart_upload:
            chart_path = Path(directory) / f"plano{chart_upload['suffix']}"
            with chart_path.open("wb") as target:
                shutil.copyfileobj(chart.file, target)
        try:
            result = audit_document(path, chart_path)
        except AuditDocumentError as exc:
            raise HTTPException(422, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(422, "Não foi possível ler o arquivo. Verifique se ele abre e está no formato original.") from exc

    if save_history:
        return record_audit(user["id"], upload["filename"], chart_upload["filename"] if chart_upload else None, result)
    return result


@router.post("/audit/report-pdf")
def audit_report_pdf_endpoint(payload: AuditReportRequest, authorization: Optional[str] = Header(None)):
    from app.auth import get_current_user
    from app.engine.audit_report import render_audit_report

    get_current_user(authorization)
    return Response(
        render_audit_report(payload),
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="Relatorio_Auditoria.pdf"'},
    )


# ==============================================================================
# MÓDULO MAPA DE CONCILIAÇÃO CONTÁBIL (BALANCETE Q-MAX)
# ==============================================================================

@router.post("/balance-sheet/upload")
async def balance_sheet_upload_endpoint(
    file: UploadFile = File(...)
):
    """
    Realiza o upload e parsing automático do balancete contábil Q-MAX:
    - Extrai metadados (Empresa em B1, CNPJ em B2, Período em B3)
    - Lê tabela de contas a partir da linha 8
    - Identifica contas analíticas de Ativo (1) e Passivo/PL (2)
    - Retorna a lista de contas para geração automática das fichas de conciliação
    """
    from app.engine.balance_sheet_parser import parse_qmax_balance_sheet
    import tempfile

    suffix = Path(file.filename or "balancete.xlsx").suffix.lower()
    if suffix not in (".xlsx", ".xls", ".xlsm", ".csv", ".xml"):
        raise HTTPException(400, "Formato do balancete não suportado. Envie um arquivo Excel (.xlsx, .xls, .xlsm), XML (.xml) ou CSV.")

    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp_f:
        content = await file.read()
        tmp_f.write(content)
        tmp_path = tmp_f.name

    try:
        parsed = parse_qmax_balance_sheet(tmp_path)
        return parsed
    except Exception as exc:
        raise HTTPException(400, f"Falha ao ler o balancete: {str(exc)}")
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


@router.post("/balance-sheet/upload-dywidag")
async def balance_sheet_upload_dywidag_endpoint(
    completo_file: UploadFile = File(...),
    analitico_file: UploadFile = File(...),
):
    """
    Realiza o upload e parsing do Mapa de Conciliação no modo DYWIDAG (2 arquivos):
    - `completo_file`: Balancete Completo com todas as contas (popula a aba Balancete)
    - `analitico_file`: Balancete Analítico com as contas que receberão Fichas de Conciliação
      (usando 'Saldo atual' / 'Saldo base' nos grupos 1 e 2)
    Aceita XML SpreadsheetML (Protheus), .xlsx, .xls, .xlsm e .csv.
    """
    from app.engine.balance_sheet_parser import parse_dywidag_balance_sheets
    import tempfile

    allowed_exts = (".xml", ".xlsx", ".xls", ".xlsm", ".csv")
    comp_suffix = Path(completo_file.filename or "completo.xml").suffix.lower()
    ana_suffix = Path(analitico_file.filename or "analitico.xml").suffix.lower()

    if comp_suffix not in allowed_exts:
        raise HTTPException(400, "Formato do arquivo COMPLETO não suportado. Envie .xml, .xlsx, .xls, .xlsm ou .csv.")
    if ana_suffix not in allowed_exts:
        raise HTTPException(400, "Formato do arquivo ANALÍTICO não suportado. Envie .xml, .xlsx, .xls, .xlsm ou .csv.")

    tmp_comp = ""
    tmp_ana = ""
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=comp_suffix) as f1:
            f1.write(await completo_file.read())
            tmp_comp = f1.name
        with tempfile.NamedTemporaryFile(delete=False, suffix=ana_suffix) as f2:
            f2.write(await analitico_file.read())
            tmp_ana = f2.name

        parsed = parse_dywidag_balance_sheets(tmp_comp, tmp_ana)
        return parsed
    except Exception as exc:
        raise HTTPException(400, f"Falha ao ler os arquivos DYWIDAG: {str(exc)}")
    finally:
        for p in (tmp_comp, tmp_ana):
            if p:
                try:
                    os.remove(p)
                except OSError:
                    pass


@router.post("/balance-sheet/export-excel")
async def balance_sheet_export_excel_endpoint(
    project_data: Dict[str, Any]
):
    """
    Gera a planilha completa em Excel com:
    - Aba Capa & Informações Gerais
    - Aba Índice / Painel de Fichas
    - Aba Balancete com colunas VERIFICAR e DOCS
    - Uma aba para cada Ficha de Conciliação com fórmulas vivas do Excel
    """
    from app.engine.balance_sheet_exporter import export_balance_sheet_map_to_excel

    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    meta = project_data.get("metadata", {})
    comp = meta.get("company_name", "Empresa")[:30]
    safe_comp = re.sub(r"[^A-Za-z0-9_-]", "_", comp)
    out_filename = f"Mapa_Conciliacao_{safe_comp}_{uuid.uuid4().hex[:6]}.xlsx"
    out_path = EXPORT_DIR / out_filename

    try:
        export_balance_sheet_map_to_excel(project_data, str(out_path))
        return FileResponse(
            path=str(out_path),
            filename=out_filename,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
    except Exception as exc:
        raise HTTPException(500, f"Erro ao gerar planilha do Mapa de Conciliação: {str(exc)}")


@router.post("/balance-sheet/export-zip")
async def balance_sheet_export_zip_endpoint(
    project_data: Dict[str, Any]
):
    """
    Gera um pacote .ZIP contendo:
    - O arquivo Excel (.xlsx) completo com todas as fichas e fórmulas
    - Pasta 'documentos_suporte/' organizada com os comprovantes anexados
    """
    import zipfile
    from app.engine.balance_sheet_exporter import export_balance_sheet_map_to_excel
    import base64

    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    meta = project_data.get("metadata", {})
    comp = meta.get("company_name", "Empresa")[:30]
    safe_comp = re.sub(r"[^A-Za-z0-9_-]", "_", comp)
    zip_filename = f"Mapa_Conciliacao_{safe_comp}_{uuid.uuid4().hex[:6]}.zip"
    zip_path = EXPORT_DIR / zip_filename

    xlsx_path = EXPORT_DIR / f"temp_{uuid.uuid4().hex}.xlsx"

    try:
        export_balance_sheet_map_to_excel(project_data, str(xlsx_path))

        with zipfile.ZipFile(str(zip_path), "w", zipfile.ZIP_DEFLATED) as zf:
            # 1. Adiciona o Excel
            zf.write(str(xlsx_path), arcname=f"Mapa_Conciliacao_{safe_comp}.xlsx")

            # 2. Adiciona os documentos suporte
            fichas = project_data.get("fichas", [])
            for f in fichas:
                c_code = f.get("code", "")
                c_class = f.get("classification", "")
                folder = f"documentos_suporte/{c_code}_{re.sub(r'[^A-Za-z0-9_.-]', '_', c_class)}"

                for d in f.get("documents", []):
                    d_name = d.get("name", "documento.pdf")
                    d_b64 = d.get("base64", "")
                    if d_b64:
                        try:
                            # Remove header se houver
                            if "," in d_b64:
                                d_b64 = d_b64.split(",", 1)[1]
                            b_data = base64.b64decode(d_b64)
                            zf.writestr(f"{folder}/{d_name}", b_data)
                        except Exception:
                            pass

        return FileResponse(
            path=str(zip_path),
            filename=zip_filename,
            media_type="application/zip"
        )
    except Exception as exc:
        raise HTTPException(500, f"Erro ao gerar pacote ZIP: {str(exc)}")
    finally:
        try:
            if xlsx_path.exists():
                os.remove(str(xlsx_path))
        except OSError:
            pass


# ==============================================================================
# PERSISTÊNCIA DE MAPAS DE CONCILIAÇÃO (RETENÇÃO DE 3 DIAS + PRORROGAÇÃO)
# ==============================================================================

DEFAULT_BALANCE_SHEET_MAP_TTL_DAYS = 3


def _utc_now() -> datetime:
    from datetime import timezone
    return datetime.now(timezone.utc)


def _fmt_utc_iso(dt: datetime) -> str:
    from datetime import timezone
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_utc_iso(ts: str) -> datetime:
    from datetime import timezone
    raw = str(ts or "").strip()
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return _utc_now()


def _purge_expired_bs_maps(conn, now_iso: str) -> None:
    try:
        with conn:
            conn.execute("DELETE FROM balance_sheet_maps WHERE expires_at <= ?", (now_iso,))
    except Exception:
        pass


def _serialize_bs_map_summary(row: Any, now_dt: datetime) -> Dict[str, Any]:
    r = dict(row)
    exp_dt = _parse_utc_iso(r.get("expires_at", ""))
    rem_sec = max(0.0, (exp_dt - now_dt).total_seconds())
    return {
        "id": r["id"],
        "company_name": r.get("company_name") or "",
        "cnpj": r.get("cnpj") or "",
        "period": r.get("period") or "",
        "filename": r.get("filename") or "",
        "source_mode": r.get("source_mode") or "STANDARD",
        "accounts_count": int(r.get("accounts_count") or 0),
        "fichas_count": int(r.get("fichas_count") or 0),
        "reconciled_count": int(r.get("reconciled_count") or 0),
        "created_at": r.get("created_at") or "",
        "updated_at": r.get("updated_at") or "",
        "expires_at": r.get("expires_at") or "",
        "extensions_count": int(r.get("extensions_count") or 0),
        "hours_remaining": round(rem_sec / 3600.0, 1),
        "days_remaining": int(rem_sec // 86400),
    }


def _compute_bs_map_stats(accounts: List[Dict[str, Any]], fichas: Dict[str, Any]) -> Tuple[int, int, int]:
    ana_accounts = [
        a for a in accounts
        if a.get("is_analytical")
        and int(a.get("group") or 0) in (1, 2)
        and round(float(a.get("final_balance") or 0.0), 2) != 0
    ]
    reconciled = 0
    for acc in ana_accounts:
        code = str(acc.get("code") or "")
        f = fichas.get(code) if isinstance(fichas, dict) else None
        if not f:
            continue
        items = f.get("items") or []
        sum_d = sum(float(it.get("debit") or 0.0) for it in items)
        sum_c = sum(float(it.get("credit") or 0.0) for it in items)
        ficha_bal = sum_d - sum_c
        bs_bal = float(acc.get("final_balance") or 0.0)
        is_bal = abs(ficha_bal - bs_bal) < 0.01
        has_support = bool(f.get("documents")) or bool(str(f.get("support_doc_note") or "").strip()) or bool(str(f.get("observations") or "").strip())
        if is_bal and has_support:
            reconciled += 1
    return len(accounts), len(ana_accounts), reconciled


@router.get("/balance-sheet/maps")
def list_balance_sheet_maps_endpoint(authorization: Optional[str] = Header(None)):
    """Lista os Mapas de Conciliação salvos do usuário (retidos por 3 dias, prorrogáveis)."""
    from app.auth import get_current_user
    auth_u = get_current_user(authorization)
    now_dt = _utc_now()
    now_iso = _fmt_utc_iso(now_dt)

    conn = get_connection()
    try:
        _purge_expired_bs_maps(conn, now_iso)
        rows = conn.execute(
            """
            SELECT id, user_id, company_name, cnpj, period, filename, source_mode,
                   accounts_count, fichas_count, reconciled_count,
                   created_at, updated_at, expires_at, extensions_count
            FROM balance_sheet_maps
            WHERE user_id = ? AND expires_at > ?
            ORDER BY updated_at DESC
            LIMIT 50
            """,
            (auth_u["id"], now_iso),
        ).fetchall()
        return [_serialize_bs_map_summary(r, now_dt) for r in rows]
    finally:
        conn.close()


@router.get("/balance-sheet/maps/{map_id}")
def get_balance_sheet_map_endpoint(map_id: str, authorization: Optional[str] = Header(None)):
    """Carrega um Mapa de Conciliação salvo completo pelo ID."""
    from app.auth import get_current_user
    auth_u = get_current_user(authorization)
    now_dt = _utc_now()
    now_iso = _fmt_utc_iso(now_dt)

    conn = get_connection()
    try:
        _purge_expired_bs_maps(conn, now_iso)
        row = conn.execute(
            "SELECT * FROM balance_sheet_maps WHERE id = ?",
            (map_id,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Mapa de conciliação não encontrado ou já expirado.")
        if row["user_id"] != auth_u["id"]:
            raise HTTPException(403, "Acesso negado: este mapa pertence a outro usuário.")
        summary = _serialize_bs_map_summary(row, now_dt)
        try:
            payload = json.loads(row["payload_json"])
        except Exception:
            payload = {}
        return {**summary, "payload": payload}
    finally:
        conn.close()


@router.post("/balance-sheet/maps")
def save_balance_sheet_map_endpoint(
    body: Dict[str, Any],
    authorization: Optional[str] = Header(None),
):
    """
    Salva (cria ou atualiza) um Mapa de Conciliação do usuário.
    Novos mapas ficam salvos por 3 dias; atualizações preservam o prazo vigente.
    """
    from app.auth import get_current_user
    from datetime import timedelta
    auth_u = get_current_user(authorization)
    now_dt = _utc_now()
    now_iso = _fmt_utc_iso(now_dt)

    map_id = str(body.get("id") or "").strip()
    metadata = body.get("metadata") or {}
    accounts = body.get("accounts") or []
    fichas = body.get("fichas") or {}
    filename = str(body.get("filename") or body.get("uploadedFilename") or "").strip()
    selected_code = str(body.get("selectedAccountCode") or "").strip()

    company_name = str(metadata.get("company_name") or "").strip() or "EMPRESA CONTÁBIL"
    cnpj = str(metadata.get("cnpj") or "").strip()
    period = str(metadata.get("period") or "").strip()
    source_mode = str(metadata.get("source_mode") or "STANDARD").strip().upper()
    if source_mode not in ("STANDARD", "DYWIDAG"):
        source_mode = "STANDARD"

    accounts_count, fichas_count, reconciled_count = _compute_bs_map_stats(accounts, fichas)
    payload_obj = {
        "metadata": metadata,
        "accounts": accounts,
        "fichas": fichas,
        "selectedAccountCode": selected_code,
        "uploadedFilename": filename,
    }
    payload_json = json.dumps(payload_obj, ensure_ascii=False)

    conn = get_connection()
    try:
        _purge_expired_bs_maps(conn, now_iso)
        existing = None
        if map_id:
            existing = conn.execute(
                "SELECT * FROM balance_sheet_maps WHERE id = ?",
                (map_id,),
            ).fetchone()
            if existing and existing["user_id"] != auth_u["id"]:
                raise HTTPException(403, "Acesso negado: este mapa pertence a outro usuário.")

        if existing:
            with conn:
                conn.execute(
                    """
                    UPDATE balance_sheet_maps
                    SET company_name = ?, cnpj = ?, period = ?, filename = ?, source_mode = ?,
                        accounts_count = ?, fichas_count = ?, reconciled_count = ?,
                        payload_json = ?, updated_at = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (
                        company_name,
                        cnpj,
                        period,
                        filename,
                        source_mode,
                        accounts_count,
                        fichas_count,
                        reconciled_count,
                        payload_json,
                        now_iso,
                        map_id,
                        auth_u["id"],
                    ),
                )
            row = conn.execute("SELECT * FROM balance_sheet_maps WHERE id = ?", (map_id,)).fetchone()
            return _serialize_bs_map_summary(row, now_dt)
        else:
            new_id = f"bsmap_{uuid.uuid4().hex[:12]}"
            expires_iso = _fmt_utc_iso(now_dt + timedelta(days=DEFAULT_BALANCE_SHEET_MAP_TTL_DAYS))
            with conn:
                conn.execute(
                    """
                    INSERT INTO balance_sheet_maps (
                        id, user_id, company_name, cnpj, period, filename, source_mode,
                        accounts_count, fichas_count, reconciled_count, payload_json,
                        created_at, updated_at, expires_at, extensions_count
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                    """,
                    (
                        new_id,
                        auth_u["id"],
                        company_name,
                        cnpj,
                        period,
                        filename,
                        source_mode,
                        accounts_count,
                        fichas_count,
                        reconciled_count,
                        payload_json,
                        now_iso,
                        now_iso,
                        expires_iso,
                    ),
                )
            row = conn.execute("SELECT * FROM balance_sheet_maps WHERE id = ?", (new_id,)).fetchone()
            return _serialize_bs_map_summary(row, now_dt)
    finally:
        conn.close()


@router.post("/balance-sheet/maps/{map_id}/extend")
def extend_balance_sheet_map_endpoint(
    map_id: str,
    body: Optional[Dict[str, Any]] = None,
    authorization: Optional[str] = Header(None),
):
    """Prorroga o prazo de retenção de um Mapa de Conciliação salvo (padrão +3 dias)."""
    from app.auth import get_current_user
    from datetime import timedelta
    auth_u = get_current_user(authorization)
    now_dt = _utc_now()
    now_iso = _fmt_utc_iso(now_dt)

    req_days = DEFAULT_BALANCE_SHEET_MAP_TTL_DAYS
    if body and body.get("days") is not None:
        try:
            req_days = max(1, min(30, int(body.get("days"))))
        except (ValueError, TypeError):
            req_days = DEFAULT_BALANCE_SHEET_MAP_TTL_DAYS

    conn = get_connection()
    try:
        _purge_expired_bs_maps(conn, now_iso)
        row = conn.execute("SELECT * FROM balance_sheet_maps WHERE id = ?", (map_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Mapa de conciliação não encontrado ou já expirado.")
        if row["user_id"] != auth_u["id"]:
            raise HTTPException(403, "Acesso negado: este mapa pertence a outro usuário.")

        cur_exp = _parse_utc_iso(row["expires_at"])
        base_dt = cur_exp if cur_exp > now_dt else now_dt
        new_exp_dt = base_dt + timedelta(days=req_days)
        new_exp_iso = _fmt_utc_iso(new_exp_dt)
        new_ext_count = int(row["extensions_count"] or 0) + 1

        with conn:
            conn.execute(
                """
                UPDATE balance_sheet_maps
                SET expires_at = ?, extensions_count = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (new_exp_iso, new_ext_count, now_iso, map_id, auth_u["id"]),
            )
        updated = conn.execute("SELECT * FROM balance_sheet_maps WHERE id = ?", (map_id,)).fetchone()
        return {
            **_serialize_bs_map_summary(updated, now_dt),
            "extended_days": req_days,
        }
    finally:
        conn.close()


@router.delete("/balance-sheet/maps/{map_id}")
def delete_balance_sheet_map_endpoint(map_id: str, authorization: Optional[str] = Header(None)):
    """Remove um Mapa de Conciliação salvo do usuário."""
    from app.auth import get_current_user
    auth_u = get_current_user(authorization)

    conn = get_connection()
    try:
        row = conn.execute("SELECT id, user_id FROM balance_sheet_maps WHERE id = ?", (map_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Mapa de conciliação não encontrado.")
        if row["user_id"] != auth_u["id"]:
            raise HTTPException(403, "Acesso negado: este mapa pertence a outro usuário.")
        with conn:
            conn.execute("DELETE FROM balance_sheet_maps WHERE id = ? AND user_id = ?", (map_id, auth_u["id"]))
        return {"success": True, "deleted_id": map_id}
    finally:
        conn.close()


# ==============================================================================
# MÓDULO DE AUTENTICAÇÃO E CONTROLE DE ACESSO (MULTI-USUÁRIO)
# ==============================================================================

@router.post("/auth/login")
async def login_endpoint(payload: Dict[str, Any]):
    """Autentica o usuário com e-mail e senha, retornando token JWT e perfil."""
    from app.auth import verify_password, create_access_token
    email = str(payload.get("email", "")).strip().lower()
    password = str(payload.get("password", ""))

    if not email or not password:
        raise HTTPException(400, "E-mail e senha são obrigatórios.")

    conn = get_connection()
    try:
        user = conn.execute("SELECT * FROM users WHERE LOWER(email) = LOWER(?)", (email,)).fetchone()
    finally:
        conn.close()
    if not user:
        raise HTTPException(401, "E-mail ou senha incorretos.")

    if not user["is_active"]:
        raise HTTPException(403, "Acesso desativado. Contate o administrador do sistema.")

    if not verify_password(password, user["password_hash"]):
        raise HTTPException(401, "E-mail ou senha incorretos.")

    u_data = {
        "id": user["id"],
        "name": user["name"],
        "email": user["email"],
        "role": user["role"]
    }
    token = create_access_token(u_data)
    try:
        from app.api.activity_routes import touch_online_user, record_user_activity_async
        touch_online_user(u_data, current_module="Login")
        record_user_activity_async(u_data, "LOGIN", "SISTEMA", "Entrou no sistema")
    except Exception:
        pass
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": u_data
    }


@router.get("/auth/me")
async def get_me_endpoint(authorization: Optional[str] = Header(None)):
    """Retorna os dados do usuário autenticado a partir do token."""
    from app.auth import get_current_user
    return get_current_user(authorization)


@router.get("/auth/users")
async def list_users_endpoint(authorization: Optional[str] = Header(None)):
    """Lista todos os usuários cadastrados (apenas para perfil ADMIN)."""
    from app.auth import get_current_user
    current = get_current_user(authorization)
    if current.get("role") != "ADMIN":
        raise HTTPException(403, "Acesso restrito ao Administrador.")

    conn = get_connection()
    try:
        rows = conn.execute("SELECT id, name, email, role, is_active, created_at FROM users ORDER BY name ASC").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@router.post("/auth/users")
async def create_user_endpoint(payload: Dict[str, Any], authorization: Optional[str] = Header(None)):
    """Cria um novo usuário no sistema (apenas para perfil ADMIN)."""
    from app.auth import get_current_user, hash_password
    current = get_current_user(authorization)
    if current.get("role") != "ADMIN":
        raise HTTPException(403, "Apenas o Administrador pode cadastrar novos usuários.")

    name = str(payload.get("name", "")).strip()
    email = str(payload.get("email", "")).strip().lower()
    password = str(payload.get("password", ""))
    role = str(payload.get("role", "ANALYST")).strip().upper()
    if role not in ("ADMIN", "ANALYST"):
        role = "ANALYST"

    if not name or not email or not password:
        raise HTTPException(400, "Nome, e-mail e senha inicial são obrigatórios.")
    if len(password) < 6:
        raise HTTPException(400, "A senha deve ter no mínimo 6 caracteres.")

    conn = get_connection()
    try:
        exists = conn.execute("SELECT id FROM users WHERE LOWER(email) = LOWER(?)", (email,)).fetchone()
        if exists:
            raise HTTPException(400, f"O e-mail '{email}' já está em uso por outro usuário.")

        uid = f"user_{uuid.uuid4().hex[:12]}"
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        pwd_hash = hash_password(password)

        with conn:
            conn.execute(
                "INSERT INTO users (id, name, email, password_hash, role, is_active, created_at) VALUES (?, ?, ?, ?, ?, 1, ?)",
                (uid, name, email, pwd_hash, role, now)
            )
    finally:
        conn.close()

    return {
        "success": True,
        "message": f"Usuário '{name}' criado com sucesso!",
        "user": {
            "id": uid,
            "name": name,
            "email": email,
            "role": role,
            "is_active": True,
            "created_at": now
        }
    }


@router.patch("/auth/users/{user_id}")
async def update_user_endpoint(user_id: str, payload: Dict[str, Any], authorization: Optional[str] = Header(None)):
    """Altera dados, status ou senha de um usuário (apenas para perfil ADMIN)."""
    from app.auth import get_current_user, hash_password
    current = get_current_user(authorization)
    if current.get("role") != "ADMIN":
        raise HTTPException(403, "Apenas o Administrador pode editar usuários.")

    conn = get_connection()
    try:
        target = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not target:
            raise HTTPException(404, "Usuário não encontrado.")

        if current["id"] == user_id and payload.get("is_active") is False:
            raise HTTPException(400, "Você não pode desativar o seu próprio acesso de administrador.")

        with conn:
            if "name" in payload and payload["name"]:
                conn.execute("UPDATE users SET name = ? WHERE id = ?", (str(payload["name"]).strip(), user_id))
            if "role" in payload and str(payload["role"]).upper() in ("ADMIN", "ANALYST"):
                conn.execute("UPDATE users SET role = ? WHERE id = ?", (str(payload["role"]).upper(), user_id))
            if "is_active" in payload:
                conn.execute("UPDATE users SET is_active = ? WHERE id = ?", (1 if payload["is_active"] else 0, user_id))
            if "password" in payload and payload["password"]:
                if len(str(payload["password"])) < 6:
                    raise HTTPException(400, "A nova senha deve ter no mínimo 6 caracteres.")
                new_hash = hash_password(str(payload["password"]))
                conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_hash, user_id))
    finally:
        conn.close()

    return {"success": True, "message": "Usuário atualizado com sucesso."}


@router.post("/auth/change-password")
async def change_password_endpoint(payload: Dict[str, Any], authorization: Optional[str] = Header(None)):
    """Permite ao usuário autenticado alterar sua própria senha."""
    from app.auth import get_current_user, verify_password, hash_password
    current = get_current_user(authorization)
    old_pwd = str(payload.get("old_password", ""))
    new_pwd = str(payload.get("new_password", ""))

    if not old_pwd or not new_pwd:
        raise HTTPException(400, "Senha atual e nova senha são obrigatórias.")
    if len(new_pwd) < 6:
        raise HTTPException(400, "A nova senha deve ter no mínimo 6 caracteres.")

    conn = get_connection()
    try:
        row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (current["id"],)).fetchone()
        if not verify_password(old_pwd, row["password_hash"]):
            raise HTTPException(400, "A senha atual informada está incorreta.")

        with conn:
            conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(new_pwd), current["id"]))
    finally:
        conn.close()

    return {"success": True, "message": "Sua senha foi alterada com sucesso!"}


@router.post("/reconciliation/compare-documents")
async def reconciliation_compare_documents_endpoint(
    file_a: UploadFile = File(...),
    file_b: UploadFile = File(...),
    preset: str = Form("folha_x_razao_salarios"),
):
    """Compara e concilia dois documentos contábeis distintos (ex.: Folha Líquidos × Razão Salários)."""
    import tempfile
    from app.engine.doc_compare_processor import compare_folha_vs_razao_salarios

    allowed = (".xls", ".xlsx", ".xlsm", ".csv")
    tmp_a = None
    tmp_b = None
    try:
        suf_a = Path(file_a.filename or "").suffix.lower() or ".xls"
        suf_b = Path(file_b.filename or "").suffix.lower() or ".xls"
        if suf_a not in allowed or suf_b not in allowed:
            raise HTTPException(400, "Formato não suportado. Envie planilhas Excel (.xls, .xlsx, .xlsm) ou CSV.")
        with tempfile.NamedTemporaryFile(delete=False, suffix=suf_a) as tfa:
            tfa.write(await file_a.read())
            tmp_a = tfa.name
        with tempfile.NamedTemporaryFile(delete=False, suffix=suf_b) as tfb:
            tfb.write(await file_b.read())
            tmp_b = tfb.name

        return compare_folha_vs_razao_salarios(
            tmp_a,
            file_a.filename or "documento_a",
            tmp_b,
            file_b.filename or "documento_b",
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"Erro ao comparar documentos: {str(exc)}")
    finally:
        for tp in (tmp_a, tmp_b):
            if tp:
                try:
                    os.remove(tp)
                except OSError:
                    pass


@router.post("/reconciliation/compare-documents/export-excel")
async def reconciliation_compare_documents_export_excel_endpoint(payload: Dict[str, Any]):
    """Exporta o comparativo entre documentos para Excel (.xlsx)."""
    from app.engine.doc_compare_processor import export_doc_compare_to_excel

    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    out_filename = f"Comparativo_Documentos_{uuid.uuid4().hex[:6]}.xlsx"
    out_path = EXPORT_DIR / out_filename
    try:
        export_doc_compare_to_excel(payload, str(out_path))
        return FileResponse(
            path=str(out_path),
            filename=out_filename,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    except Exception as exc:
        raise HTTPException(500, f"Erro ao exportar comparativo: {str(exc)}")



