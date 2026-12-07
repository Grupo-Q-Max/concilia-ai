"""Validate identities, periods and declared balances before merging ledger files."""

import calendar
import re
from datetime import date, datetime
from decimal import Decimal

from app.engine.monthly_v5 import parse_ledger_date


def _period(metadata, rows):
    dates = [parse_ledger_date(row["trans_date"]) for row in rows]
    if not dates or any(day is None for day in dates):
        raise ValueError("Todos os lançamentos precisam ter uma data válida para consolidar.")
    first, last = min(dates), max(dates)
    declared = re.findall(r"\d{2}/\d{2}/\d{4}", metadata["period"])
    if len(declared) == 2:
        start, end = (datetime.strptime(item, "%d/%m/%Y").date() for item in declared)
        if not start <= first <= last <= end:
            raise ValueError("Há lançamentos fora do período declarado no Razão.")
        return start, end
    return first.replace(day=1), last.replace(day=calendar.monthrange(last.year, last.month)[1])


def _company_code(metadata):
    return re.sub(r"\D", "", metadata["cnpj"])


def consolidate_ledgers(parsed_ledgers, mode):
    sources = [(parsed["metadata"], parsed["transactions"]) for parsed in parsed_ledgers]
    first_metadata = sources[0][0]
    accounts = {metadata["account_code"] for metadata, _ in sources}
    natures = {(metadata["account_type"], metadata.get("account_nature")) for metadata, _ in sources}
    companies = [_company_code(metadata) for metadata, _ in sources]
    if len(accounts) != 1 or not re.fullmatch(r"\d[\d.]*", next(iter(accounts))) or len(natures) != 1:
        raise ValueError("Os arquivos precisam ter a mesma conta contábil identificada e a mesma natureza.")
    if any(len(company) != 14 for company in companies):
        raise ValueError("Todos os arquivos precisam informar o CNPJ da empresa.")

    periods = [(_period(metadata, rows), metadata, rows) for metadata, rows in sources]
    directions = {-1, 1}
    for _, metadata, rows in periods:
        if not metadata["has_explicit_initial_balance"] or rows[-1].get("reported_balance") is None:
            raise ValueError("Informe Razões com saldo inicial e saldo final declarados para consolidar.")
        movement = sum((row["amount"] if row["trans_type"] == "DEBIT" else -row["amount"] for row in rows), Decimal(0))
        directions &= {
            sign for sign in directions
            if metadata["initial_balance"] + sign * movement == metadata["final_reported_balance"]
        }
    if not directions:
        raise ValueError("Os saldos declarados não conferem com a movimentação e a convenção dos arquivos.")

    if mode == "branches":
        if len(set(companies)) != len(companies) or len({company[:8] for company in companies}) != 1:
            raise ValueError("A consolidação de filiais exige CNPJs distintos com a mesma raiz.")
        if len({period for period, _, _ in periods}) != 1:
            raise ValueError("Os arquivos das filiais precisam cobrir o mesmo período.")
        periods.sort(key=lambda item: _company_code(item[1]))
        initial = sum((metadata["initial_balance"] for _, metadata, _ in periods), Decimal(0))
        final = sum((metadata["final_reported_balance"] for _, metadata, _ in periods), Decimal(0))
    else:
        if len(set(companies)) != 1:
            raise ValueError("A consolidação por períodos exige o mesmo CNPJ em todos os arquivos.")
        periods.sort(key=lambda item: item[0])
        for (previous, previous_metadata, _), (following, next_metadata, _) in zip(periods, periods[1:]):
            if following[0] <= previous[1] or _month_number(following[0]) > _month_number(previous[1]) + 1:
                raise ValueError("Envie períodos consecutivos sem sobreposição.")
            if previous_metadata["final_reported_balance"] != next_metadata["initial_balance"]:
                raise ValueError("O saldo final de um arquivo difere do saldo inicial do arquivo seguinte.")
        initial = periods[0][1]["initial_balance"]
        final = periods[-1][1]["final_reported_balance"]

    transactions = []
    for _, source_metadata, rows in periods:
        entity = _company_code(source_metadata) if mode == "branches" else None
        for row in rows:
            transactions.append(dict(row, row_index=len(transactions), source_entity=entity))
    metadata = {
        **first_metadata,
        "company_name": "Consolidação de filiais" if mode == "branches" else first_metadata["company_name"],
        "cnpj": "" if mode == "branches" else first_metadata["cnpj"],
        "period": f"{periods[0][0][0]:%d/%m/%Y} - {periods[-1][0][1]:%d/%m/%Y}",
        "initial_balance": initial,
        "final_reported_balance": final,
    }
    return metadata, transactions


def _month_number(day: date) -> int:
    return day.year * 12 + day.month
