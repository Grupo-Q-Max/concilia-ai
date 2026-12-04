"""Validation and source tracking for additions to an existing reconciliation."""

import re
from decimal import Decimal

from app.engine.balance_validator import audit_accounting_balance
from app.engine.composition import money
from app.engine.monthly_v5 import parse_ledger_date


def build_continuation(job, existing, metadata, incoming):
    """Return the new rows and the cumulative accounting balance, without modifying prior rows."""
    previous_days = [parse_ledger_date(row["trans_date"]) for row in existing]
    incoming_days = [parse_ledger_date(row["trans_date"]) for row in incoming]
    if not previous_days or not incoming_days or None in previous_days or None in incoming_days:
        raise ValueError("O Razão precisa ter datas válidas para continuar a conciliação.")
    last = max(previous_days)
    first = min(incoming_days)
    if (first.year, first.month) <= (last.year, last.month):
        raise ValueError("Envie um Razão de competência posterior. As datas já importadas foram preservadas.")

    old_cnpj = re.sub(r"\D", "", job.get("cnpj") or "")
    new_cnpj = re.sub(r"\D", "", metadata.get("cnpj") or "")
    if old_cnpj and new_cnpj and old_cnpj != new_cnpj:
        raise ValueError("O CNPJ do novo Razão é diferente do documento em aberto.")
    old_account = str(job.get("account_code") or "")
    new_account = str(metadata.get("account_code") or "")
    if old_account and new_account and "(" not in new_account and "(" not in old_account and old_account != new_account:
        raise ValueError("A conta contábil do novo Razão é diferente da conciliação em aberto.")
    if metadata.get("account_type") != job.get("account_type") and "(" not in new_account:
        raise ValueError("A natureza da conta do novo Razão é diferente da conciliação em aberto.")

    old_rows = [dict(row, amount=money(row["amount"])) for row in existing]
    original_balance = money(job["initial_balance"])
    previous_balance = money(job["final_reported_balance"])
    previous_audit = audit_accounting_balance(original_balance, previous_balance, old_rows)
    if previous_audit["is_monthly_reset_detected"]:
        # Some source systems report only the last month's movement in the balance column.
        previous_balance = original_balance + money(previous_audit["period_net_debtor"])
    credits = sum((money(t["amount"]) for t in incoming if t["trans_type"] == "CREDIT"), Decimal("0.00"))
    debits = sum((money(t["amount"]) for t in incoming if t["trans_type"] == "DEBIT"), Decimal("0.00"))
    last_balance = previous_balance + debits - credits
    reported = money(metadata["final_reported_balance"])
    initial = metadata.get("has_explicit_initial_balance")
    has_running_balance = any(t.get("reported_balance") is not None for t in incoming)
    if initial and money(metadata["initial_balance"]) != previous_balance:
        raise ValueError("O saldo anterior do novo Razão não corresponde ao saldo final da conciliação em aberto.")
    if has_running_balance and reported != last_balance and (initial or reported != debits - credits):
        raise ValueError("O saldo final do novo Razão não confere com o saldo anterior e as novas movimentações.")

    # Keep stable row identifiers in the existing job. Reprocessing uses the same offset.
    offset = max(int(row["row_index"]) for row in existing) + 1
    new_rows = [dict(row, row_index=offset + i) for i, row in enumerate(incoming)]
    audit = audit_accounting_balance(original_balance, last_balance, old_rows + new_rows)
    if not audit["is_exact_cumulative_match"]:
        raise ValueError("A equação conjunta com o mês anterior não fecha. Confira os saldos do Razão.")

    last_day = max(incoming_days)
    label = metadata.get("period")
    if not label or label == "N/D":
        label = first.strftime("%m/%Y")
        if (last_day.year, last_day.month) != (first.year, first.month):
            label += " a " + last_day.strftime("%m/%Y")
    old_period = job.get("period")
    period = f"{old_period} + {label}" if old_period and old_period != "N/D" else label
    if len(period) > 100:
        first_day = min(previous_days)
        period = f"{first_day:%d/%m/%Y} a {last_day:%d/%m/%Y}"
    return new_rows, last_balance, period, audit, offset
