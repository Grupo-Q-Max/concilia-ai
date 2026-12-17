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
from typing import List, Dict, Any, Literal, Optional, Tuple
from fastapi import APIRouter, UploadFile, File, Form, HTTPException, Query, Header, Depends
from fastapi.responses import FileResponse, JSONResponse, Response

from app.config import UPLOAD_DIR, EXPORT_DIR, load_settings, save_settings
from app.database import get_connection
from app.auth import require_admin, require_authenticated_user
from app.operations_security_v5 import validate_upload_batch, validate_uploaded_file_v5
from app.engine.parser import parse_accounting_ledger
from app.engine.ledger_consolidation import consolidate_ledgers
from app.retention import (RETENTION_DAYS as DEFAULT_BALANCE_SHEET_MAP_TTL_DAYS, delete_jobs,
                           describe_retention as _enrich_retention_fields, format_expiration as _fmt_utc_iso, parse_expiration,
                           remove_pending_uploads, utc_now as _utc_now)
from app.engine.balance_validator import audit_accounting_balance
from app.engine.reconciler import run_reconciliation
from app.engine.exporter import export_reconciliation_excel, export_reconciliation_pdf
from app.schemas import JobSummaryResponse, ManualMatchRequest

from app.engine.composition import composition, composition_sources, money


def lock_reconciliation_job(conn, job_id):
    if isinstance(conn, sqlite3.Connection):
        conn.execute("BEGIN IMMEDIATE")
        suffix = ""
    else:
        conn.execute("BEGIN")
        suffix = " FOR UPDATE"
    return conn.execute("SELECT * FROM jobs WHERE id=?" + suffix, (job_id,)).fetchone()


# CONCILIA_V5_PAYMENT_DETAILS
def payment_details(transactions, reconciliations, account_type):
    lookup = {t["id"]: t for t in transactions}
    details = []
    invoice_type, payment_type = ("DEBIT", "CREDIT") if account_type == "RECEIVABLE" else ("CREDIT", "DEBIT")

    for r in reconciliations:
        if r.get("status") != "CONFIRMED":
            continue

        inv = lookup.get(r.get("invoice_trans_id"))
        pay = lookup.get(r.get("payment_trans_id"))

        if not inv or not pay:
            continue

        if inv["trans_type"] != invoice_type or pay["trans_type"] != payment_type:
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
def current_composition(conn, job, transactions=None, reconciliations=None):

    from app.engine.opening_storage_v5 import opening_state
    from app.engine.opening_matching_v5 import opening_audit

    job = dict(job)

    tx = transactions if transactions is not None else [
        dict(row) for row in conn.execute(
            "SELECT * FROM transactions WHERE job_id=? ORDER BY row_index", (job["id"],)
        )
    ]

    original, opening_rows, links = opening_state(
        conn, job["id"]
    )

    if reconciliations is None:
        reconciliations = [
            dict(row) for row in conn.execute("SELECT * FROM reconciliations WHERE job_id=?", (job["id"],))
        ]

    verified_no_movements = json.loads(job.get("metadata_json") or "{}").get("verified_no_movements") is True
    result = composition(job, tx, original, verified_no_movements=verified_no_movements)

    result["payment_details"] = payment_details(
        tx, reconciliations, job.get("account_type")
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
    result["valid"] = total == reported and (bool(tx) or verified_no_movements)

    return result



# CONCILIA_V5_LIVE_SUMMARY
def refresh_live_summary(conn, job_id, summary, transactions=None, reconciliations=None):
    tx = transactions if transactions is not None else [
        dict(row) for row in conn.execute("SELECT * FROM transactions WHERE job_id=?", (job_id,))
    ]
    if reconciliations is None:
        rec = [
            dict(row) for row in conn.execute(
                "SELECT * FROM reconciliations WHERE job_id=? AND status='CONFIRMED'", (job_id,)
            )
        ]
    else:
        rec = [row for row in reconciliations if row["status"] == "CONFIRMED"]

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

@router.get("/settings", dependencies=[Depends(require_authenticated_user)])
def get_system_settings():
    return load_settings()

@router.post("/settings", dependencies=[Depends(require_admin)])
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

def _source_basename(path):
    return Path(str(path).replace(chr(92), "/")).name


def _ledger_file_hash(path):
    from hashlib import file_digest

    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def _read_stored_ledger(path, mapping, filename):
    mapping = mapping or {}
    parsed = parse_accounting_ledger(
        str(path), header_row=mapping.get("header_row"), column_mapping=mapping.get("mapping"),
        source_account=mapping.get("source_account"),
    )
    source = mapping.get("source_filename") or filename
    source_filename = _source_basename(source)[:255] if source else None
    for row in parsed["transactions"]:
        row["source_filename"] = source_filename
    return parsed


def _read_verified_ledger(source, verified_files):
    path = UPLOAD_DIR / _source_basename(source["file_path"])
    if not path.is_file():
        raise HTTPException(409, "Um dos arquivos de origem não está disponível.")
    digest = _ledger_file_hash(path)
    if source.get("file_hash") and digest != source["file_hash"]:
        raise HTTPException(409, "Um dos arquivos de origem foi alterado.")
    parsed = _read_stored_ledger(path, source.get("mapping"), source.get("filename"))
    if _ledger_file_hash(path) != digest:
        raise HTTPException(409, "Um dos arquivos de origem foi alterado durante a leitura.")
    verified_files[path] = digest
    return parsed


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


        stored_metadata = json.loads(job_data.get("metadata_json") or "{}")
        origins = stored_metadata.get("consolidation_sources") or []
        verified_files = {}
        if origins:
            try:
                metadata, raw_transactions = consolidate_ledgers(
                    [_read_verified_ledger(source, verified_files) for source in origins],
                    stored_metadata["consolidation_mode"],
                )
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
        else:
            source = stored_metadata.get("import_mapping_v5") or {}
            path = UPLOAD_DIR / _source_basename(job_data["file_path"])
            if not path.is_file():
                raise HTTPException(409, "Origens indisponíveis. Importe novamente os arquivos originais.")
            parsed = _read_verified_ledger({
                "file_path": path.name, "file_hash": source.get("file_hash"), "mapping": source,
                "filename": job_data["filename"],
            }, verified_files)
            metadata = parsed["metadata"]
            raw_transactions = list(parsed["transactions"])

        for source in stored_metadata.get("continuation_sources", []):
            parsed = _read_verified_ledger(source, verified_files)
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

        if not raw_transactions and not metadata.get("verified_no_movements"):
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

        if not math_audit["is_exact_cumulative_match"]:
            raise HTTPException(422, "A equação contábil acumulada não fecha.")

        def ledger_identity(t):
            balance = t.get("reported_balance")

            return (
                int(t["row_index"]),
                t.get("source_entity"),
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

        if not transactions and not metadata.get("verified_no_movements"):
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
                category, status, matched_amount, remaining_amount, is_reversal, is_duplicate,
                source_entity, source_filename, source_row
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                t["id"], job_id, t["row_index"], t["trans_date"], t["history"],
                t["trans_type"], str(t["amount"]),
                str(t["reported_balance"]) if t["reported_balance"] is not None else None,
                t["extracted_nf"], t["extracted_supplier"], t["cleaned_supplier"],
                t["category"], t["status"], str(t["matched_amount"]),
                str(t["remaining_amount"]), t["is_reversal"], t["is_duplicate"],
                t.get("source_entity"), t.get("source_filename"), t.get("source_row"),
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

        if any(not path.is_file() or _ledger_file_hash(path) != digest for path, digest in verified_files.items()):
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

def _trunc_ledger_field(value, max_length):
    return None if value is None else str(value)[:max_length]


def _store_ledger_job(
    conn, job_id, filename, saved_path, metadata, math_audit, result, user_id, job_expires_iso,
    *, import_config=None, consolidation_sources=None, consolidation_mode=None,
):
    summary = result["summary"]
    acc_type = metadata.get("account_type") or "PAYABLE"
    raw_transactions = result["transactions"]
    conn.execute("""
    INSERT INTO jobs (
        id, filename, file_path, created_at, company_name, cnpj, period, account_code,
        initial_balance, final_reported_balance, total_credits, total_debits,
        period_net_movement, status, account_type, math_validation_status, math_explanation, metadata_json, user_id,
        expires_at, extensions_count
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        job_id,
        _trunc_ledger_field(filename, 255),
        str(saved_path),
        datetime.now().isoformat(),
        _trunc_ledger_field(metadata["company_name"], 255),
        _trunc_ledger_field(metadata["cnpj"], 50),
        _trunc_ledger_field(metadata["period"], 100),
        _trunc_ledger_field(metadata["account_code"], 100),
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
                "verified_no_movements": bool(metadata.get("verified_no_movements") and not raw_transactions),
                "reported_balances_verified": bool(
                    metadata.get("has_explicit_initial_balance")
                    and (metadata.get("verified_no_movements") or (
                        raw_transactions and raw_transactions[-1].get("reported_balance") is not None
                    ))
                    and math_audit["is_exact_cumulative_match"]
                ),
                "consolidation_sources": consolidation_sources or [],
                "consolidation_mode": consolidation_mode if consolidation_sources else None,
            },
            ensure_ascii=False
        ),
        user_id,
        job_expires_iso,
        0
    ))



def _store_ledger_entries(conn, job_id, result, filename, *, continuation=False):
    transactions = result["transactions"]
    reconciliations = result["reconciliations"]
    for t in transactions:
        conn.execute("""
        INSERT INTO transactions (
            id, job_id, row_index, trans_date, history, trans_type, amount,
            reported_balance, extracted_nf, extracted_supplier, cleaned_supplier,
            category, status, matched_amount, remaining_amount, is_reversal, is_duplicate,
            source_entity, source_filename, source_row
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            t["id"],
            job_id,
            t["row_index"],
            _trunc_ledger_field(t["trans_date"], 50),
            t["history"],
            _trunc_ledger_field(t["trans_type"], 50),
            str(t["amount"]),
            str(t["reported_balance"]) if t["reported_balance"] is not None else None,
            _trunc_ledger_field(t["extracted_nf"], 100),
            _trunc_ledger_field(t["extracted_supplier"], 255),
            _trunc_ledger_field(t["cleaned_supplier"], 255),
            _trunc_ledger_field(t["category"], 100),
            _trunc_ledger_field(t["status"], 50),
            str(t["matched_amount"]),
            str(t["remaining_amount"]),
            t["is_reversal"],
            t["is_duplicate"],
            t.get("source_entity"),
            t.get("source_filename"),
            t.get("source_row"),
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
            _trunc_ledger_field(r["match_type"], 50),
            r["invoice_trans_id"],
            r["payment_trans_id"],
            _trunc_ledger_field(r["nf"], 100),
            _trunc_ledger_field(r["supplier"], 255),
            r["invoice_amount"],
            r["payment_amount"],
            r["reconciled_amount"],
            r["difference"],
            r["confidence_score"],
            _trunc_ledger_field(r["status"], 50),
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


@router.post("/import/accounts")
def import_ledger_accounts(
    file: UploadFile = File(...), account_codes: List[str] = Form(...),
    file_hash: str = Form(...), user: dict = Depends(require_authenticated_user),
):
    from datetime import timedelta
    from tempfile import TemporaryDirectory
    from app.engine.import_mapping_v5 import validate_ledger_account
    from app.engine.import_preview_v5 import receive_preview_file_v5
    from app.engine.parser import ledger_account_frames, universal_read_spreadsheet

    validate_uploaded_file_v5(file)
    if not account_codes or len(set(account_codes)) != len(account_codes):
        raise HTTPException(400, "Selecione contas diferentes para importar.")

    filename = _source_basename(file.filename or "razao")
    with TemporaryDirectory() as folder:
        path, digest = receive_preview_file_v5(file, folder)
        if digest != file_hash:
            raise HTTPException(409, "O arquivo mudou depois da prévia. Analise-o novamente.")

        try:
            frames = ledger_account_frames(universal_read_spreadsheet(str(path)))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if len(frames) < 2 or any(code not in frames for code in account_codes):
            raise HTTPException(400, "As contas selecionadas não correspondem à planilha analisada.")

        batch = []
        for code in account_codes:
            try:
                parsed, audit = validate_ledger_account(frames[code])
            except ValueError as exc:
                raise HTTPException(422, f"Conta {code}. {exc}") from exc
            job_id = str(uuid.uuid4())
            meta = parsed["metadata"]
            for row in parsed["transactions"]:
                row["source_filename"] = filename[:255]
            result = run_reconciliation(job_id, parsed["transactions"], account_type=meta["account_type"])
            batch.append((job_id, code, meta, audit, result))

        saved_path = UPLOAD_DIR / f"{uuid.uuid4()}_contas{path.suffix}"
        conn = get_connection()
        committed = False
        created_file = False
        try:
            with path.open("rb") as source, saved_path.open("xb") as target:
                created_file = True
                shutil.copyfileobj(source, target)
            expires = _fmt_utc_iso(_utc_now() + timedelta(days=DEFAULT_BALANCE_SHEET_MAP_TTL_DAYS))
            with conn:
                for job_id, code, meta, audit, result in batch:
                    label = f"{code} · {filename}"
                    _store_ledger_job(
                        conn, job_id, label, saved_path, meta, audit, result, user["id"], expires,
                        import_config={"file_hash": digest, "source_account": code, "source_filename": filename},
                    )
                    _store_ledger_entries(conn, job_id, result, label)
            committed = True
        finally:
            conn.close()
            if created_file and not committed:
                saved_path.unlink(missing_ok=True)

    return {"jobs": [{"id": job_id, "account_code": code} for job_id, code, *_ in batch]}


@router.post("/upload")
def upload_and_process_ledger(
    file: Optional[UploadFile] = File(None),
    files: Optional[List[UploadFile]] = File(None),
    header_row: Optional[int] = Form(None),
    column_mapping: Optional[str] = Form(None),
    mapping_fingerprint: Optional[str] = Form(None),
    continue_job_id: Optional[str] = Form(None),
    consolidation_mode: Literal["periods", "branches"] = Form("periods"),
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

    validate_upload_batch(upload_list)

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
    created_paths = []
    consolidation_sources = []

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
                created_paths.append(saved_path)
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
            parse_result = _read_stored_ledger(saved_path, import_config, filename)

            metadata = parse_result["metadata"]
            raw_transactions = parse_result["transactions"]
        else:
            parsed_ledgers = []
            seen_hashes = set()
            for index, upload in enumerate(upload_list):
                name = upload.filename
                suffix = Path(name).suffix.lower()
                if suffix not in ALLOWED_EXTENSIONS:
                    raise HTTPException(400, f"Formato de '{name}' não suportado.")
                source_path = UPLOAD_DIR / f"{job_id}_{index}{suffix}"
                with source_path.open("xb") as target:
                    created_paths.append(source_path)
                    shutil.copyfileobj(upload.file, target)
                digest = _ledger_file_hash(source_path)
                if digest in seen_hashes:
                    raise HTTPException(409, f"O arquivo '{name}' foi enviado mais de uma vez.")
                seen_hashes.add(digest)
                source_mapping = import_config if index == 0 and mapped else None
                if source_mapping and digest != source_mapping["file_hash"]:
                    raise HTTPException(409, "O primeiro arquivo foi alterado após a validação.")
                parsed = _read_stored_ledger(source_path, source_mapping, name)
                parsed_ledgers.append(parsed)
                consolidation_sources.append({
                    "filename": name,
                    "file_path": source_path.name,
                    "file_hash": digest,
                    "mapping": source_mapping,
                    "cnpj": parsed["metadata"]["cnpj"],
                    "account_code": parsed["metadata"]["account_code"],
                    "period": parsed["metadata"]["period"],
                    "initial_balance": str(parsed["metadata"]["initial_balance"]),
                    "final_balance": str(parsed["metadata"]["final_reported_balance"]),
                })
            metadata, raw_transactions = consolidate_ledgers(parsed_ledgers, consolidation_mode)
            filename = f"Consolidado ({len(upload_list)} arquivos): " + ", ".join(source["filename"] for source in consolidation_sources)
            saved_path = created_paths[0]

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
            if stored.get("consolidation_mode") == "branches":
                raise HTTPException(409, "Importe o novo período das filiais em uma conciliação separada.")
            original_sources = stored.get("consolidation_sources") or []
            if any(source["file_hash"] == file_hash for source in [*original_sources, *sources]):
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
        summary = reconcile_result["summary"]
        
        # 4. Save into Database
        from datetime import timedelta as _td
        user_id = auth_user["id"]
        now_utc_dt = _utc_now()
        job_expires_iso = _fmt_utc_iso(now_utc_dt + _td(days=DEFAULT_BALANCE_SHEET_MAP_TTL_DAYS))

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
                _store_ledger_job(
                    conn, job_id, filename, saved_path, metadata, math_audit, reconcile_result,
                    user_id, job_expires_iso, import_config=import_config,
                    consolidation_sources=consolidation_sources, consolidation_mode=consolidation_mode,
                )
            _store_ledger_entries(conn, job_id, reconcile_result, filename, continuation=bool(continuation))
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

        if not committed:
            for path in created_paths:
                path.unlink(missing_ok=True)

@router.get("/jobs")
def list_jobs(authorization: Optional[str] = Header(None)):
    from app.auth import get_current_user
    user = get_current_user(authorization)
    now_dt = _utc_now()
    now_iso = _fmt_utc_iso(now_dt)
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT id, filename, created_at, company_name, cnpj, period, account_code,
                   initial_balance, final_reported_balance, total_credits, total_debits,
                   period_net_movement, status, account_type, math_validation_status,
                   user_id, expires_at, extensions_count
            FROM jobs
            WHERE user_id = ? AND (expires_at IS NULL OR expires_at = '' OR expires_at > ?)
            ORDER BY created_at DESC, id DESC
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
        cur_exp = parse_expiration(cur_exp_raw) if cur_exp_raw else now_dt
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
        transactions = [dict(row) for row in conn.execute(
            "SELECT * FROM transactions WHERE job_id = ? ORDER BY row_index", (job_id,)
        )]
        reconciliations = [dict(row) for row in conn.execute(
            "SELECT * FROM reconciliations WHERE job_id = ?", (job_id,)
        )]
        summary = refresh_live_summary(conn, job_id, meta.get("summary", {}), transactions, reconciliations)
        summary["composition_v3"] = current_composition(conn, job_data, transactions, reconciliations)

        from app.engine.closing_v5 import closing_summary_v5
        from app.engine.monthly_v5 import monthly_evolution_v5

        summary["closing_v5"] = closing_summary_v5(job_data, summary["composition_v3"])
        distribution = {}
        for tx in transactions:
            item = distribution.setdefault(tx["status"], {"status": tx["status"], "cnt": 0, "total_amt": Decimal(0)})
            item["cnt"] += 1
            item["total_amt"] += Decimal(str(tx["amount"]))
        status_distribution = [dict(item, total_amt=str(item["total_amt"])) for item in distribution.values()]
        monthly_evolution = monthly_evolution_v5(conn, job_id, transactions)

        result = {
            "job": job_data,
            "summary": summary,
            "math_audit": math_explanation,
            "status_distribution": status_distribution,
            "monthly_evolution": monthly_evolution
        }
        if include_reconciled:
            result["reconciled"] = list_reconciled_pairs(conn, job_id)
            default_filename = job_data["filename"] if not (
                meta.get("consolidation_sources") or meta.get("continuation_sources")
            ) else None
            summary["composition_sources"] = composition_sources(
                summary["composition_v3"], transactions, default_filename
            )
        return result
    finally:
        conn.close()

@router.get("/reconciliation/{job_id}/closing-review")
def get_closing_review(job_id: str, user=Depends(require_authenticated_user)):
    from app.auth import assert_job_owner
    from app.engine.closing_review import build_closing_review

    conn = get_connection()
    try:
        assert_job_owner(conn, job_id, user)
        job = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not job:
            raise HTTPException(404, "Documento não encontrado.")
        return build_closing_review(conn, job, current_composition)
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
        if inv.get("source_entity") != pay.get("source_entity"):
            raise HTTPException(409, "Selecione lançamentos da mesma filial.")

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

        allow_flagged_manual = (
            payload.approval_source == "MANUAL" and bool(payload.confirm_review)
        )

        if not allow_flagged_manual and any(
            t.get("is_reversal") or t.get("is_duplicate")
            for t in (inv, pay)
        ):
            raise HTTPException(
                409, "Estorno ou duplicidade exige revisao."
            )

        try:

            invoice_before = validate_manual_links_v5(
                conn, job_id, inv, account_type=acc_type, allow_flagged=allow_flagged_manual
            )

            payment_before = validate_manual_links_v5(
                conn, job_id, pay, account_type=acc_type, allow_flagged=allow_flagged_manual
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
def export_excel(job_id: str, authorization: Optional[str] = Header(None)):

    # CONCILIA_V5_FULL_EXCEL_ROUTE_25G
    from app.auth import get_current_user
    current_user = get_current_user(authorization)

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

        try:

            sheets = collect_full_snapshot_v5(
                conn, job_id, current_user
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
def export_pdf(job_id: str, authorization: Optional[str] = Header(None)):

    # CONCILIA_V5_FULL_PDF_ROUTE_26_TURBO
    from app.auth import get_current_user
    current_user = get_current_user(authorization)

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

        try:

            sheets = collect_full_snapshot_v5(
                conn, job_id, current_user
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
    user = get_current_user(authorization)
    conn = get_connection()
    try:
        count = delete_jobs(conn, owner_id=user["id"])
        remove_pending_uploads(conn, UPLOAD_DIR)
        return {"success": True, "deleted_count": count}
    finally:
        conn.close()


@router.delete("/history/{job_id}")
def delete_history_job_v2(job_id: str, authorization: Optional[str] = Header(None)):
    from app.auth import get_current_user, assert_job_owner
    user = get_current_user(authorization)
    conn = get_connection()
    try:
        assert_job_owner(conn, job_id, user)
        if not delete_jobs(conn, owner_id=user["id"], job_id=job_id):
            raise HTTPException(404, "Documento não encontrado.")
        remove_pending_uploads(conn, UPLOAD_DIR)
        return {"success": True}
    finally:
        conn.close()


@router.post("/reconciliation/{job_id}/opening/preview")
def opening_preview(
    job_id: str,
    file: UploadFile = File(...),
    header_row: Optional[int] = Form(None),
    authorization: Optional[str] = Header(None)
):
    from app.auth import get_current_user, assert_job_owner
    current_user = get_current_user(authorization)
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
            with path.open("wb") as target:
                shutil.copyfileobj(file.file, target)
            res = inspect_opening_spreadsheet(str(path), custom_header_row=header_row)
            res['filename'] = file.filename
            res['job_initial_balance'] = job_init
            return res
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"Erro ao pré-visualizar a planilha de saldo anterior: {str(exc)}")


@router.post("/reconciliation/{job_id}/opening/validate")
def opening_validate(
    job_id: str,
    file: UploadFile = File(...),
    header_row: int = Form(...),
    mapping_json: str = Form(...),
    authorization: Optional[str] = Header(None)
):
    from app.auth import get_current_user, assert_job_owner
    current_user = get_current_user(authorization)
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
            with path.open("wb") as target:
                shutil.copyfileobj(file.file, target)
            res = validate_opening_spreadsheet(str(path), header_row=header_row, column_mapping=mapping, job_initial_balance=job_init, account_type=acc_type)
            return res
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"Erro ao validar a planilha de saldo anterior: {str(exc)}")


@router.post("/reconciliation/{job_id}/opening")
def attach_opening(
    job_id: str,
    file: UploadFile = File(...),
    header_row: Optional[int] = Form(None),
    column_mapping: Optional[str] = Form(None),
    authorization: Optional[str] = Header(None)
):
    from app.auth import get_current_user, assert_job_owner
    current_user = get_current_user(authorization)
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
        if json.loads(job["metadata_json"] or "{}").get("consolidation_mode") == "branches":
            raise HTTPException(409, "Anexe o saldo anterior na conciliação individual de cada filial.")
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
            with path.open("wb") as target:
                shutil.copyfileobj(file.file, target)
            rows = read_opening(str(path), None, column_mapping=mapping_dict, header_row=header_row, account_type=acc_type)
            if not rows:
                raise HTTPException(
                    400,
                    f"A planilha '{file.filename}' foi lida, mas nenhum lançamento com valor/data foi identificado. "
                    "Certifique-se de que o arquivo possui colunas com Data, Histórico e Valor/Crédito."
                )
            filename = _source_basename(file.filename)[:255]
            for row in rows:
                row["opening_source"]["filename"] = filename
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
            lock_reconciliation_job(conn, job_id)
            assert_job_owner(conn, job_id, current_user)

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
def export_tab(job_id: str, tab: str, authorization: Optional[str] = Header(None)):
    from app.auth import get_current_user, assert_job_owner
    current_user = get_current_user(authorization)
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
        data=get_job_summary(job_id, authorization=authorization)
        summary=data['summary']
        sheets={'Resumo':[{'Empresa':job['company_name'],'Periodo':job['period'],'Saldo anterior':job['initial_balance'],'Debitos':job['total_debits'],'Creditos':job['total_credits'],'Saldo final':job['final_reported_balance'],**{k:v for k,v in summary.items() if not isinstance(v,(dict,list))}}], 'Evolucao mensal':data['monthly_evolution'],'Status':data['status_distribution']}
    elif tab=='composition':
        from app.engine.full_export_v5 import clean_records
        from app.engine.tab_export import format_composition_export_rows

        result = get_job_summary(job_id, authorization=authorization)['summary']['composition_v3']
        sheets = {
            'Resumo': [{key: value for key, value in result.items()
                        if key not in ('rows', 'payment_details', 'opening_rows')}],
            'Composicao': format_composition_export_rows(result['rows']),
            'Detalhamento das Baixas': result['payment_details'],
        }
        if result['opening_rows']:
            sheets['Saldo anterior residual'] = clean_records(result['opening_rows'])
    elif tab=='reconciled': sheets={'Conciliados':get_reconciled_pairs(job_id, authorization=authorization)}
    elif tab=='open': sheets={'Notas em aberto':get_open_invoices(job_id, authorization=authorization)}
    elif tab=='divergences':
        d=get_divergences(job_id, authorization=authorization); sheets={'Divergencias':d['divergent_pairs'],'Debitos sem provisao':d['unmapped_debits']}
    elif tab=='manual': sheets={'Notas pendentes':get_open_invoices(job_id, authorization=authorization),'Pagamentos pendentes':get_divergences(job_id, authorization=authorization)['unmapped_debits']}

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

    elif tab=='suppliers': sheets={'Fornecedores':get_supplier_summary(job_id, authorization=authorization)}
    elif tab=='history': sheets={'Historico':[{k:j.get(k) for k in ('filename','company_name','cnpj','period','created_at','status','initial_balance','final_reported_balance')} for j in list_jobs(authorization=authorization)]}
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
        payments_by_amount.setdefault((pay.get("source_entity"), b), []).append(entry)
        if nf2 and nf2 not in ("S/N", "0"):
            payments_by_nf.setdefault((pay.get("source_entity"), nf2), []).append(entry)
        if alias2:
            payments_by_nf.setdefault((pay.get("source_entity"), alias2), []).append(entry)

    suggestions = []
    counterparty_txt = "cliente" if account_type == "RECEIVABLE" else "fornecedor"

    for inv, a, nf1, alias1 in invoice_meta:
        entity = inv.get("source_entity")
        candidates_seen = set()
        candidates = []

        # Target candidate pool by stage for maximum responsiveness and speed
        if stage == 1:
            # Stage 1: Exact matches only (same NF and same amount, or same supplier if NF absent)
            if nf1 and nf1 not in ("S/N", "0"):
                for entry in payments_by_nf.get((entity, nf1), []):
                    if entry[1] == a and entry[0]["id"] not in candidates_seen:
                        candidates_seen.add(entry[0]["id"])
                        candidates.append(entry)
                        if len(candidates) >= 5:
                            break
            else:
                for entry in payments_by_amount.get((entity, a), []):
                    if entry[0]["id"] not in candidates_seen and v5_supplier_match(inv, entry[0]):
                        candidates_seen.add(entry[0]["id"])
                        candidates.append(entry)
                        if len(candidates) >= 5:
                            break

        elif stage == 2:
            # Stage 2: Fiscal equivalent aliases only
            if alias1:
                for entry in payments_by_nf.get((entity, alias1), []):
                    if entry[0]["id"] not in candidates_seen:
                        candidates_seen.add(entry[0]["id"])
                        candidates.append(entry)
                        if len(candidates) >= 5:
                            break

        elif stage == 3:
            # Stage 3: Partial payments on same NF (different amounts)
            if nf1 and nf1 not in ("S/N", "0"):
                for entry in payments_by_nf.get((entity, nf1), []):
                    if entry[1] != a and entry[0]["id"] not in candidates_seen:
                        candidates_seen.add(entry[0]["id"])
                        candidates.append(entry)
                        if len(candidates) >= 5:
                            break

        elif stage == 4:
            # Stage 4: Same supplier and same amount, but different NFs
            for entry in payments_by_amount.get((entity, a), []):
                nf2 = entry[2]
                if entry[0]["id"] not in candidates_seen and nf1 and nf2 and nf1 != nf2:
                    if v5_supplier_match(inv, entry[0]):
                        candidates_seen.add(entry[0]["id"])
                        candidates.append(entry)
                        if len(candidates) >= 3:
                            break

        elif stage == 5:
            # Stage 5: Same amount without supplier match (low evidence)
            for entry in payments_by_amount.get((entity, a), []):
                if entry[0]["id"] not in candidates_seen and not v5_supplier_match(inv, entry[0]):
                    candidates_seen.add(entry[0]["id"])
                    candidates.append(entry)
                    if len(candidates) >= 2:
                        break

        else:
            # Stage None (All): search all candidates
            for entry in payments_by_amount.get((entity, a), []):
                p = entry[0]
                if p["id"] not in candidates_seen:
                    candidates_seen.add(p["id"])
                    candidates.append(entry)
                    if len(candidates) >= 5:
                        break

            if nf1 and nf1 not in ("S/N", "0"):
                for entry in payments_by_nf.get((entity, nf1), []):
                    p = entry[0]
                    if p["id"] not in candidates_seen:
                        candidates_seen.add(p["id"])
                        candidates.append(entry)
                        if len(candidates) >= 5:
                            break

            if alias1:
                for entry in payments_by_nf.get((entity, alias1), []):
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
        job = lock_reconciliation_job(conn, job_id)
        assert_job_owner(conn, job_id, current_user)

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

@router.post("/import/preview", dependencies=[Depends(require_authenticated_user)])
def import_preview_v5(
    file: UploadFile = File(...),
    header_row: Optional[int] = Form(None),
    offer_accounts: bool = Form(False),
):
    validate_uploaded_file_v5(file)
    from app.engine.import_preview_v5 import (
        preview_upload_v5
    )

    try:
        return preview_upload_v5(
            file, header_row, offer_accounts=offer_accounts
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


@router.post("/import/validate", dependencies=[Depends(require_authenticated_user)])
def import_validate_v5(
    file: UploadFile = File(...),
    header_row: int = Form(...),
    mapping_json: str = Form(...)
):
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
