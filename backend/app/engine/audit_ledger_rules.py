"""Review dates, origins, balances and contra accounts in the Livro Razão."""

import re
from collections import Counter, defaultdict
from decimal import Decimal

from app.engine.audit_input import normalize
from app.engine.audit_ledger import LedgerEntry, LedgerReader
from app.engine.audit_rules import build_audit_result, format_audit_amount


_RULES = {
    "razao_natureza": ("Natureza da movimentação", "Confira o lançamento, o saldo acumulado e a natureza da conta no plano contábil."),
    "razao_contrapartida": ("Contrapartida por lote e data", "Confira as partidas do lote no diário e corrija a conta, o valor ou o vínculo, se necessário."),
    "razao_periodo": ("Datas do período", "Confira a data contábil do lançamento e a competência usada para emitir o Razão."),
    "razao_manual": ("Origem manual", "Confira o histórico, o documento de suporte e o registro de origem no ERP."),
}
_QMAX_NATURE = {"1": "D", "2": "C", "3": "D", "4": "C"}
_MANUAL_HISTORY = re.compile(r"^(?:\[manual\]|origem\s*:\s*manual\b|(?:lancamento|digitacao) manual\b)")
_SYSTEM_ORIGINS = {
    "automatico", "automatica", "integracao", "integrado", "integrada", "importacao", "importado", "importada", "sistema",
}


def _origin(entry: LedgerEntry) -> str:
    origin = normalize(entry.origin)
    if origin in {"manual", "digitacao", "digitado", "digitada", "lancamento manual"}:
        return "manual"
    if origin in _SYSTEM_ORIGINS:
        return "sistema"
    return "manual" if _MANUAL_HISTORY.match(normalize(entry.history)) else "indefinida"


def _nature(entry: LedgerEntry, chart: dict[str, str] | None) -> str | None:
    account = entry.account
    reference = chart.get(account.code) if chart else None
    if reference and account.classification and reference != account.classification:
        return None
    expected = _QMAX_NATURE.get((reference or account.classification).split(".")[0].lstrip("0"))
    if expected and re.match(r"^\(\s*-\s*\)", account.name):
        return "C" if expected == "D" else "D"
    return expected


def _unmatched_lot(entries: list[LedgerEntry]) -> list[tuple[LedgerEntry | None, Decimal, str]]:
    """Consume opposite amounts once, including postings split across several accounts."""
    debit_totals: Counter = Counter()
    credit_totals: Counter = Counter()
    examples = {}
    for entry in entries:
        movement = entry.movement
        if not movement:
            continue
        key = entry.account.code, entry.counterpart
        totals = debit_totals if movement > 0 else credit_totals
        totals[key] += abs(movement)
        examples.setdefault((movement > 0, key), entry)

    for (account, counterpart), amount in debit_totals.items():
        if counterpart and account != counterpart:
            reciprocal = (counterpart, account)
            matched = min(amount, credit_totals[reciprocal])
            debit_totals[(account, counterpart)] -= matched
            if matched:
                credit_totals[reciprocal] -= matched

    problems = []
    for is_debit, totals, opposite in ((True, debit_totals, credit_totals), (False, credit_totals, debit_totals)):
        for (account, counterpart), amount in totals.items():
            if not counterpart or not amount or account == counterpart:
                continue
            unspecified = (counterpart, "")
            matched = min(amount, opposite[unspecified])
            if matched:
                opposite[unspecified] -= matched
            if amount > matched:
                entry = examples[(is_debit, (account, counterpart))]
                problems.append((entry, amount - matched,
                                 f"A conta de contrapartida {counterpart} não cobre o valor no lado oposto do lote."))
    if problems:
        return problems

    # For unspecified postings, each account must have enough opposite value in other accounts.
    unassigned_debit = {account: amount for (account, code), amount in debit_totals.items() if not code and amount}
    unassigned_credit = {account: amount for (account, code), amount in credit_totals.items() if not code and amount}
    available = min(sum(unassigned_debit.values()), sum(unassigned_credit.values()))
    for account in dict.fromkeys([*unassigned_debit, *unassigned_credit]):
        same_account = unassigned_debit.get(account, 0) + unassigned_credit.get(account, 0)
        if same_account > available:
            problems.append((None, same_account - available,
                             f"O lote não tem contrapartida suficiente em outra conta para a conta {account}."))
    return problems


def audit_ledger(reader: LedgerReader, title: str, chart: dict[str, str] | None) -> dict:
    findings: list[dict] = []
    notes: dict[str, str] = {}
    rows = []
    lots: dict[tuple, list[LedgerEntry]] = defaultdict(list)
    period = reader.period
    if period:
        notes["razao_periodo"] = f"Período informado: {period[0]:%d/%m/%Y} a {period[1]:%d/%m/%Y}."

    def add(rule: str, detail: str, entry: LedgerEntry | None = None, *, critical: bool = False,
            amount: Decimal | None = None, label: str = "Documento") -> None:
        source = ""
        if entry:
            label = " · ".join(part for part in (entry.account.code, entry.account.name) if part) or "Conta sem identificação"
            location = [entry.source]
            if entry.date:
                location.append(entry.date.strftime("%d/%m/%Y"))
            if entry.lot:
                location.append(f"Lote {entry.lot}")
            source = " · ".join(location)
            if amount is None and entry.movement is not None:
                amount = abs(entry.movement)
        name, suggestion = _RULES[rule]
        findings.append({"rule_id": rule, "rule": name, "severity": "critico" if critical else "atencao",
                         "account": label, "source": source, "amount": amount, "detail": detail, "suggestion": suggestion})

    if not period:
        add("razao_periodo", "Não foi possível identificar um único período válido no cabeçalho do Razão.")

    unidentified_origins = missing_nature = inconsistent_balances = checked_nature = 0
    for entry in reader.entries:
        movement = entry.movement
        nature = _nature(entry, chart)
        origin = _origin(entry)
        if entry.date is None:
            add("razao_periodo", "Lançamento com data ausente ou ilegível.", entry)
        elif period and not period[0] <= entry.date <= period[1]:
            add("razao_periodo", f"Lançamento fora do período de {period[0]:%d/%m/%Y} a {period[1]:%d/%m/%Y}.", entry, critical=True)
        if entry.lot and entry.date:
            lots[entry.date, entry.lot].append(entry)
        elif movement != 0:
            add("razao_contrapartida", "Falta lote ou data para localizar a partida no Razão.", entry)

        if origin == "manual":
            add("razao_manual", "Lançamento identificado como manual no campo de origem ou no histórico.", entry)
        elif origin == "indefinida":
            unidentified_origins += 1

        if movement:
            if not nature or entry.balance is None:
                missing_nature += 1
            elif entry.previous is not None and entry.previous + movement != entry.balance:
                inconsistent_balances += 1
            else:
                checked_nature += 1
                before = entry.previous if entry.previous is not None else entry.balance - movement
                factor = 1 if nature == "D" else -1
                if entry.balance * factor < min(before * factor, 0):
                    expected = "devedora" if nature == "D" else "credora"
                    add("razao_natureza", f"O movimento gerou ou aumentou um saldo de natureza oposta à esperada ({expected}). "
                        f"Saldo acumulado de {format_audit_amount(before)} para {format_audit_amount(entry.balance)}.", entry)

        rows.append({
            "code": entry.account.code, "classification": entry.account.classification, "account": entry.account.name,
            "date": entry.date, "lot": entry.lot, "description": entry.history, "counterpart": entry.counterpart,
            "debit": entry.debit, "credit": entry.credit, "balance": entry.balance, "source": entry.source,
            "origin": origin,
        })

    if unidentified_origins:
        add("razao_manual", f"{unidentified_origins} lançamento(s) sem origem conclusiva no arquivo.")
    if missing_nature:
        add("razao_natureza", f"Não há natureza esperada ou saldo acumulado legível para {missing_nature} lançamento(s).")
    if inconsistent_balances:
        add("razao_natureza", f"Em {inconsistent_balances} lançamento(s), o saldo acumulado não confere com o movimento informado.")
    notes["razao_natureza"] = (f"{checked_nature} movimento(s) conferido(s) pelo saldo acumulado e pela classificação Q-MAX. "
                              "Estornos e baixas que preservam ou corrigem a natureza do saldo são aceitos.")

    for (day, number), entries in lots.items():
        label = f"Lote {number} · {day:%d/%m/%Y}"
        if any(entry.movement is None or (entry.debit and entry.credit) or not entry.account.code for entry in entries):
            add("razao_contrapartida", "O lote tem valores ilegíveis, conta ausente ou débito e crédito na mesma linha.", label=label)
            continue
        difference = sum(entry.movement for entry in entries)
        if difference:
            add("razao_contrapartida", "O total a débito difere do total a crédito neste Razão.",
                critical=True, amount=difference, label=label)
        for entry in entries:
            if entry.counterpart == entry.account.code:
                add("razao_contrapartida", "A contrapartida informada é a própria conta.", entry, critical=True)
        if not difference:
            for entry, amount, detail in _unmatched_lot(entries):
                add("razao_contrapartida", detail, entry, critical=True, amount=amount, label=label)

    notes["razao_contrapartida"] = f"{len(lots)} lote(s) agrupado(s) por data. Partidas compostas são conferidas pelo valor e pelas contas do lote."
    return {"kind": "razao", "title": title, "rows": rows, "audit": build_audit_result(_RULES, findings, notes)}
