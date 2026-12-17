"""Review a company's stored evidence for a single accounting month."""

import calendar
import json
import re
from datetime import date, timedelta
from decimal import Decimal

from app.engine.closing_v5 import closing_summary_v5
from app.engine.composition import money
from app.engine.matching_v5 import normalize_nf, normalize_supplier
from app.engine.monthly_v5 import parse_ledger_date
from app.engine.payroll_registry import company_cnpj, valid_competence
from app.retention import format_expiration, is_expired, utc_now


def report_competence(period):
    period = (period or "").strip()
    if match := re.fullmatch(r"(0[1-9]|1[0-2])/([0-9]{4})", period):
        period = f"{match[2]}-{match[1]}"
    if valid_competence(period):
        return period
    dates = re.findall(r"\b(?:\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2})\b", period)
    if len(dates) != 2:
        return None
    start, end = map(parse_ledger_date, dates)
    if start and end and start.day == 1 and (start.year, start.month) == (end.year, end.month):
        if end.day == calendar.monthrange(end.year, end.month)[1]:
            return start.isoformat()[:7]
    return None


def _identity(nf, supplier, side):
    document = normalize_nf(nf)
    party = normalize_supplier(supplier)
    return (document, party, side) if document and party else None


def _positions(composition):
    positions = {}
    unidentified = 0
    for row in composition["rows"]:
        value = money(row["value"])
        if not value:
            continue
        key = _identity(row.get("nf"), row.get("supplier"), value > 0)
        if not key or not row.get("transaction_id") or row.get("status") == "DIVERGÊNCIA DE CENTAVOS":
            unidentified += 1
            continue
        entry = positions.setdefault(key, {"nf": row["nf"], "supplier": row["supplier"], "value": Decimal(0), "rows": []})
        entry["value"] += value
        entry["rows"].append({field: row.get(field) for field in ("date", "history", "value", "transaction_id")})
    return positions, unidentified


def _comparison(previous, current, previous_data, current_data, previous_month):
    prior, prior_unidentified = _positions(previous_data)
    live, live_unidentified = _positions(current_data)
    complete = all(
        data["valid"] and (not money(job["initial_balance"]) or data["opening_complete"])
        for data, job in ((previous_data, previous), (current_data, current))
    ) and money(previous["final_reported_balance"]) == money(current["initial_balance"])

    opening_payments = {}
    for payment in current_data["payment_details"]:
        if payment.get("origin") != "SALDO_ANTERIOR":
            continue
        key = _identity(payment.get("nf"), payment.get("supplier"), current["account_type"] == "RECEIVABLE")
        if key:
            opening_payments.setdefault(key, []).append(payment)

    result = {"previous_job_id": previous["id"], "competence": previous_month, "complete": complete,
              "unidentified_previous": prior_unidentified, "unidentified_current": live_unidentified,
              "groups": {key: [] for key in ("new", "persistent", "settled", "unconfirmed")}}
    for ident in sorted(prior.keys() | live.keys()):
        before, after = prior.get(ident), live.get(ident)
        payments = opening_payments.get(ident, [])
        if before:
            dates = {parse_ledger_date(row["date"]) for row in before["rows"] if row["date"]}
            confirmed_payments = [row for row in payments if (day := parse_ledger_date(row.get("invoice_date"))) and day in dates]
        if before and after:
            category = "persistent"
        elif after:
            category = "new"
        elif complete and sum((money(row["reconciled_amount"]) for row in confirmed_payments), Decimal(0)) == abs(before["value"]):
            category = "settled"
        else:
            category = "unconfirmed"
        result["groups"][category].append({
            "nf": (after or before)["nf"], "supplier": (after or before)["supplier"],
            "previous_balance": str(before["value"]) if before else None,
            "current_balance": str(after["value"]) if after else None,
            "previous_rows": before["rows"] if before else [], "current_rows": after["rows"] if after else [],
            "payments": [{field: row.get(field) for field in (
                "payment_date", "payment_history", "reconciled_amount", "payment_row",
            )} for row in payments],
        })
    return result


def _is_branch_consolidation(job):
    return json.loads(job["metadata_json"] or "{}").get("consolidation_mode") == "branches"


def build_closing_review(conn, active, get_composition):
    cnpj, competence = company_cnpj(active["cnpj"]), report_competence(active["period"])
    if not cnpj or not competence:
        return {"available": False, "reason": "Confira se o Razão informa o CNPJ e o período completo de uma competência."}
    if _is_branch_consolidation(active):
        return {"available": False, "reason": "Abra o Razão individual da filial para conferir o fechamento por CNPJ."}

    previous_month = (date.fromisoformat(f"{competence}-01") - timedelta(days=1)).isoformat()[:7] if competence != "0001-01" else None
    now = utc_now()
    params = (active["user_id"], format_expiration(now))
    rows = conn.execute("""
        SELECT id, user_id, cnpj, account_code, account_type, initial_balance, final_reported_balance,
               period, expires_at, math_validation_status, metadata_json
        FROM jobs WHERE user_id = ? AND (expires_at IS NULL OR expires_at = '' OR expires_at > ?)
        ORDER BY created_at DESC, id DESC
    """, params)
    ledgers = {}
    previous = None
    for job in rows:
        if company_cnpj(job["cnpj"]) != cnpj or is_expired(job["expires_at"], now) or _is_branch_consolidation(job):
            continue
        month = report_competence(job["period"])
        code = job["account_code"] or job["id"]
        if month == competence:
            ledgers.setdefault(code, job)
        if (previous_month and month == previous_month and previous is None and active["account_code"]
                and job["account_code"] == active["account_code"] and job["account_type"] == active["account_type"]):
            previous = job

    payroll = [dict(row) for row in conn.execute("""
        SELECT report_type, employee_count, pending_count, reviewed_at FROM payroll_closing_reviews
        WHERE user_id = ? AND cnpj = ? AND competence = ? ORDER BY report_type
    """, (active["user_id"], cnpj, competence))]
    bank_rows = conn.execute("""
        SELECT id, job_id, bank_name, status, period, result_json FROM bank_reconciliations
        WHERE user_id = ? AND (expires_at IS NULL OR expires_at = '' OR expires_at > ?)
        ORDER BY created_at DESC, id DESC
    """, params)
    bank = {}
    current_job_ids = {row["id"] for row in ledgers.values()}
    for row in bank_rows:
        if row["job_id"] not in current_job_ids or report_competence(row["period"]) != competence:
            continue
        key = (row["job_id"], row["bank_name"])
        if key not in bank:
            details = json.loads(row["result_json"] or "{}").get("movements_summary") or {}
            bank[key] = {"id": row["id"], "job_id": row["job_id"], "bank_name": row["bank_name"],
                         "status": row["status"], "pending_count": details.get("pending_items")}

    accounts = []
    active_data = None
    for code, job in sorted(ledgers.items()):
        data = get_composition(conn, job)
        closing = closing_summary_v5(job, data)
        if job["id"] == active["id"]:
            active_data = data
        accounts.append({"job_id": job["id"], "account_code": code if job["account_code"] else None,
                         "opening_pending": bool(money(job["initial_balance"]) and not data["opening_complete"]),
                         "opening_difference": data["opening_difference"] if data["opening_attached"] else job["initial_balance"],
                         "balance_valid": closing["valid"] and job["math_validation_status"] == "VALID",
                         "difference": data["difference"], "cent_differences": closing["cent_differences"],
                         "cent_count": sum(row.get("status") == "DIVERGÊNCIA DE CENTAVOS" for row in data["rows"]),
                         "open_count": sum(row.get("status") in ("EM ABERTO", "PARCIALMENTE CONCILIADO") for row in data["rows"])})
    comparison = _comparison(previous, active, get_composition(conn, previous),
                             active_data if active_data is not None else get_composition(conn, active),
                             previous_month) if previous else None
    return {"available": True, "cnpj": cnpj, "competence": competence, "accounts": accounts,
            "payroll": payroll, "bank": list(bank.values()), "previous_competence": previous_month, "comparison": comparison}
