"""Accounting checks for audited balance sheets and trial balances."""

import re
from collections import Counter, defaultdict
from decimal import Decimal
from typing import TYPE_CHECKING

from app.engine.audit_input import normalize

if TYPE_CHECKING:
    from app.engine.audit_documents import BalanceEntry


RULES = {
    "natureza": ("Natureza do saldo", "Confira o grupo, a natureza do saldo e se a conta é redutora."),
    "partidas": ("Partidas dobradas", "Concilie os lançamentos do período e localize débitos ou créditos sem contrapartida."),
    "niveis": ("Soma dos níveis", "Compare o saldo da conta sintética com os saldos das filhas e confira a hierarquia do plano."),
    "evolucao": ("Evolução do saldo", "Confira o saldo de abertura e os movimentos de débito e crédito da conta."),
    "equacao": ("Equação patrimonial", "Concilie Ativo, Passivo e PL e confira se o resultado em aberto foi considerado uma única vez."),
    "duplicidade": ("Contas duplicadas", "Confira as ocorrências no plano de contas e ajuste o cadastro ou a exportação."),
    "plano": ("Código e nível do plano de contas", "Confira a conta no plano de contas aprovado e ajuste o código ou a classificação na origem."),
    "grupo": ("Classificação e grupo", "Confirme a classificação no plano e revise o grupo ou a conta usada no lançamento."),
}

_RESULT_GROUPS = {"Receitas", "Despesas", "Custos", "Custos e Despesas"}
_NATURE_LABELS = {"C": "credor", "D": "devedor"}
_DRE_GROUPS = (
    ("Deduções da receita", "D", re.compile(r"(?:deducoes?|abatimentos?|devolucoes?|impostos? sobre (?:a )?(?:receitas?|vendas))\b")),
    ("Custos", "D", re.compile(r"custos?\b")),
    ("Despesas", "D", re.compile(r"(?:outras? )?despesas?\b")),
    ("Receitas", "C", re.compile(r"(?:outras? )?(?:receitas?|faturamento|vendas)\b")),
)
_DRE_SECTION_LABEL = re.compile(r"(?:custos|despesas|receitas|receita(?: operacional)? bruta|deducoes da receita)")
_DRE_SUBTOTAL = re.compile(
    r"^(?:total|subtotal|margem|ebitda|ebit)\b|^receitas?(?: operaciona(?:l|is))? liquidas?\b|"
    r"^(?:resultado|lucro|prejuizo)(?:$| (?:brut[oa]|liquid[oa]|(?:nao )?operacional|antes|apos|(?:do|no) (?:exercicio|periodo))\b)"
)


def dre_name(description: str) -> str:
    return re.sub(r"^\(\s*[+\-=]\s*\)\s*", "", normalize(description))


def dre_group(name: str) -> tuple[str, str] | None:
    return next(((label, nature) for label, nature, pattern in _DRE_GROUPS if pattern.match(name)), None)


def validate_dre(rows: list[dict], names: list[str]) -> dict:
    label, suggestion = RULES["natureza"]
    findings = []
    checked = unclassified = 0
    section = None
    for index, (row, name) in enumerate(zip(rows, names)):
        own_group = dre_group(name)
        has_children = index + 1 < len(rows) and rows[index + 1]["_indent"] > row["_indent"]
        amount = row["_nature_amount"]
        row.update(nature=None, expected_nature=None, group=None)

        if _DRE_SUBTOTAL.match(name):
            section = None
            continue
        if has_children or amount is None or _DRE_SECTION_LABEL.fullmatch(name):
            if own_group or not has_children:
                section = own_group
            continue

        group = section or own_group
        if group is None:
            unclassified += 1
            continue
        group_name, expected = group
        actual = "D" if amount < 0 else "C" if amount > 0 else None
        row.update(nature=actual, expected_nature=expected, group=group_name)
        checked += 1
        if actual and actual != expected:
            sign = "negativo" if actual == "D" else "positivo"
            findings.append({
                "rule_id": "natureza", "rule": label, "severity": "atencao",
                "account": row["description"], "source": row["source"], "amount": amount,
                "detail": (f"Saldo {sign} ({_NATURE_LABELS[actual]}) em {group_name}. "
                           f"Esperava-se saldo {_NATURE_LABELS[expected]}."),
                "suggestion": suggestion,
            })

    detail = f"{checked} conta(s) analítica(s) conferida(s)." if checked else "A conferência exige saldos analíticos em grupos identificados."
    if unclassified:
        detail += f" {unclassified} saldo(s) sem grupo identificado."
    audit = build_audit_result({"natureza": RULES["natureza"]}, findings, {"natureza": detail})
    if not checked:
        audit["severity"] = audit["checks"][0]["severity"] = "atencao"
    return audit


def format_audit_amount(value: Decimal) -> str:
    return f"R$ {value:,.2f}".translate(str.maketrans(",.", ".,"))


def _total(values) -> Decimal:
    return sum(values, Decimal(0))


def validate_balance(
    entries: list["BalanceEntry"], rows: list[dict], chart: dict[str, str] | None,
    declared_groups: list[str | None],
) -> dict:
    findings: list[dict] = []
    notes: dict[str, str] = {}

    def add(rule: str, detail: str, row: dict | None = None, *, critical: bool = False,
            amount: Decimal | None = None, suggestion: str | None = None) -> None:
        label, default_suggestion = RULES[rule]
        account = "Documento"
        if row:
            identity = " · ".join(dict.fromkeys(filter(None, (row["code"], row["classification"]))))
            account = f"{identity} — {row['description']}" if identity else row["description"]
        findings.append({
            "rule_id": rule, "rule": label,
            "severity": "critico" if critical else "atencao",
            "account": account, "source": row["source"] if row else "",
            "amount": amount if amount is not None else (row["balance"] if row else None),
            "detail": detail, "suggestion": suggestion or default_suggestion,
        })

    classes = Counter(entry.classification for entry in entries if entry.classification)
    codes = Counter(entry.code for entry in entries if entry.code)
    accounts_by_name: dict[str, list[int]] = defaultdict(list)
    by_class = {entry.classification: i for i, entry in enumerate(entries) if entry.classification}
    classifications = set(by_class)
    if chart:
        classifications.update(chart.values())
    # An ancestor is synthetic even when an intermediate level is absent from the report.
    synthetic_classes: set[str] = set()
    for classification in classifications:
        parent = classification.rpartition(".")[0]
        while parent and parent not in synthetic_classes:
            synthetic_classes.add(parent)
            parent = parent.rpartition(".")[0]
    children: dict[int, list[int]] = defaultdict(list)
    complete_tree = len(by_class) == len(entries)
    with_movements = any(entry.debit is not None or entry.credit is not None or entry.initial is not None for entry in entries)

    for i, (entry, row) in enumerate(zip(entries, rows)):
        cls = entry.classification
        if entry.code and entry.normalized_name:
            accounts_by_name[entry.normalized_name].append(i)
        if not cls:
            add("grupo", "Conta sem classificação contábil válida.", row)
        if cls and not row["group"]:
            add("grupo", "A classificação não está ligada a um grupo contábil identificado.", row)
        if row["group"] and declared_groups[i] and row["group"] != declared_groups[i]:
            add("grupo", f"A descrição indica {declared_groups[i]} dentro do grupo {row['group']}.", row)
        if cls in synthetic_classes:
            row.update(status="sintetica", expected_nature=None, reason=None)
        elif cls and (row["status"] == "divergente" or (row["status"] == "indefinido" and row["group"])):
            detail = (f"Saldo {_NATURE_LABELS[row['nature']]} em grupo de saldo {_NATURE_LABELS[row['expected_nature']]}."
                      if row["status"] == "divergente" else row["reason"])
            if row["status"] == "divergente" and row["description"].startswith("(-)"):
                detail += " A descrição indica uma possível conta redutora."
            add("natureza", detail, row)

        parent = cls.rpartition(".")[0]
        if parent:
            parent_index = by_class.get(parent)
            if parent_index is None:
                complete_tree = False
                add("plano", f"A classificação pai {parent} não consta no documento.", row)
            else:
                children[parent_index].append(i)
        if cls and classes[cls] > 1:
            add("duplicidade", f"A classificação {cls} aparece {classes[cls]} vezes.", row, critical=True)
        if entry.code and codes[entry.code] > 1:
            add("duplicidade", f"O código {entry.code} aparece {codes[entry.code]} vezes.", row, critical=True)
        if entry.has_code_column and not entry.code:
            add("plano", "Código da conta ausente.", row)
        if chart is not None and entry.code:
            reference = chart.get(entry.code)
            if reference is None:
                add("plano", f"O código {entry.code} não consta no plano de contas de referência.", row, critical=True)
            elif reference != cls:
                add("plano", f"O plano associa o código à classificação {reference}.", row, critical=True)

        if with_movements:
            if any(v is None for v in (entry.initial, entry.debit, entry.credit, entry.balance)):
                add("evolucao", "Faltam valores para conferir a evolução do saldo desta conta.", row)
            else:
                expected = entry.initial + entry.debit - entry.credit
                difference = entry.balance - expected
                if difference:
                    add("evolucao", f"Saldo calculado {format_audit_amount(expected)} e saldo informado {format_audit_amount(entry.balance)}.",
                        row, critical=True, amount=difference)

    related_pairs = 0
    for indices in accounts_by_name.values():
        for i in indices:
            entry = entries[i]
            parents, descendants, unrelated = set(), set(), set()
            for j in indices:
                other = entries[j]
                if other.code == entry.code:
                    continue
                if other.classification and entry.classification.startswith(other.classification + "."):
                    parents.add(other.code)
                elif entry.classification and other.classification.startswith(entry.classification + "."):
                    descendants.add(other.code)
                else:
                    unrelated.add(other.code)
            row = rows[i]
            if unrelated:
                codes_text = ", ".join(sorted(unrelated))
                add("duplicidade", f"Mesmo nome cadastrado também no(s) código(s) {codes_text}.", row)
            notes_for_account = []
            if parents:
                role = "Subconta sintética" if entry.classification in synthetic_classes else "Conta analítica"
                notes_for_account.append(f"{role} com o mesmo nome da sintética {', '.join(sorted(parents))}.")
            if descendants:
                related_pairs += len(descendants)
                notes_for_account.append(f"Conta sintética com o mesmo nome das subcontas {', '.join(sorted(descendants))}.")
            if notes_for_account:
                row["hierarchy_note"] = " ".join(notes_for_account)
    if related_pairs:
        notes["duplicidade"] = (f"{related_pairs} par(es) de contas homônimas na mesma hierarquia. "
                                "Essa nomenclatura é esperada entre contas sintéticas e suas subcontas.")

    if chart is None:
        add("plano", "A existência dos códigos exige o plano de contas de referência.",
            suggestion="Anexe o plano de contas vigente para comparar os códigos e as classificações.")
    elif not any(entry.code for entry in entries):
        add("plano", "O relatório não apresenta códigos de contas para comparar com o plano de referência.")
    if not with_movements:
        add("evolucao", "O documento não apresenta saldo anterior, débitos e créditos.")

    signed = [entry.balance if entry.nature or entry.balance == 0 else None for entry in entries]
    if len(by_class) != len(entries):
        add("niveis", "Há contas sem classificação válida ou com classificação repetida.")
    elif not children:
        add("niveis", "O documento não apresenta relações entre contas sintéticas e filhas.")
    else:
        for parent_index, child_indices in children.items():
            parent = signed[parent_index]
            child_values = [signed[i] for i in child_indices]
            if parent is None or any(value is None for value in child_values):
                add("niveis", "Faltam saldos com natureza identificada para somar as contas filhas.", rows[parent_index])
                continue
            subtotal = _total(child_values)
            if parent != subtotal:
                add("niveis", f"Saldo da sintética {format_audit_amount(parent)} e soma das filhas {format_audit_amount(subtotal)}.",
                    rows[parent_index], critical=True, amount=parent - subtotal)

    leaves = [entry for i, entry in enumerate(entries) if i not in children]
    if complete_tree and all(entry.debit is not None and entry.credit is not None for entry in leaves):
        debits = _total(entry.debit for entry in leaves)
        credits = _total(entry.credit for entry in leaves)
        notes["partidas"] = f"Débitos {format_audit_amount(debits)} · Créditos {format_audit_amount(credits)}"
        if debits != credits:
            add("partidas", notes["partidas"], critical=True, amount=debits - credits)
    else:
        add("partidas", "Faltam movimentos ou uma hierarquia completa para somar os débitos e créditos sem duplicação.")

    totals = []
    roots = [i for i, entry in enumerate(entries) if "." not in entry.classification]
    groups = {rows[i]["group"] for i in roots}
    if (complete_tree and "Ativo" in groups and groups & {"Passivo", "Patrimônio Líquido"}
            and all(signed[i] is not None and (rows[i]["group"] or signed[i] == 0) for i in roots)):
        equity_indices = [i for i, row in enumerate(rows) if row["group"] == "Patrimônio Líquido"
                          and rows[by_class.get(entries[i].classification.rpartition(".")[0], i)]["group"] != "Patrimônio Líquido"]
        if any(signed[i] is None for i in equity_indices):
            add("equacao", "Não foi possível separar o saldo do Patrimônio Líquido dentro do Passivo.")
        else:
            assets = _total(signed[i] for i in roots if rows[i]["group"] == "Ativo")
            embedded_equity = _total(signed[i] for i in equity_indices)
            liabilities = -_total(signed[i] for i in roots if rows[i]["group"] == "Passivo") + embedded_equity
            equity = -_total(signed[i] for i in roots if rows[i]["group"] == "Patrimônio Líquido") - embedded_equity
            open_result = -_total(signed[i] for i in roots if rows[i]["group"] in _RESULT_GROUPS)
            expected_assets = liabilities + equity + open_result
            totals = [
                {"label": "Ativo", "value": assets},
                {"label": "Passivo", "value": liabilities},
                {"label": "Patrimônio Líquido", "value": equity},
                {"label": "Resultado em aberto", "value": open_result},
                {"label": "Passivo + PL + resultado", "value": expected_assets},
                {"label": "Diferença patrimonial", "value": assets - expected_assets},
            ]
            notes["equacao"] = (f"Ativo {format_audit_amount(assets)} · Passivo {format_audit_amount(liabilities)} "
                                 f"· PL {format_audit_amount(equity)} · Resultado em aberto {format_audit_amount(open_result)} "
                                 f"· Soma {format_audit_amount(expected_assets)}")
            if assets != expected_assets:
                add("equacao", notes["equacao"], critical=True, amount=assets - expected_assets)
    else:
        add("equacao", "Faltam grupos, classificações ou saldos com natureza identificada para conferir a equação.")

    return {**build_audit_result(RULES, findings, notes), "totals": totals}


def build_audit_result(rules: dict[str, tuple[str, str]], findings: list[dict], notes: dict[str, str]) -> dict:
    severity_by_rule = defaultdict(set)
    for finding in findings:
        severity_by_rule[finding["rule_id"]].add(finding["severity"])
    checks = []
    for rule, (label, _) in rules.items():
        severities = severity_by_rule[rule]
        severity = "critico" if "critico" in severities else ("atencao" if severities else "ok")
        checks.append({"id": rule, "rule": label, "severity": severity, "detail": notes.get(rule)})
    counts = Counter(finding["severity"] for finding in findings)
    return {
        "severity": "critico" if counts["critico"] else ("atencao" if counts["atencao"] else "ok"),
        "checks": checks,
        "findings": sorted(findings, key=lambda finding: finding["severity"] != "critico"),
    }
