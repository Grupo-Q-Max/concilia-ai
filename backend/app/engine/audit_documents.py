"""Read accounting reports and check the closing balance nature of each account."""

import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.engine.audit_input import AuditDocumentError, cell_at as _cell, normalize as _normalize, read_amount as _amount
from app.engine.audit_ledger import LedgerReader, read_ledger_pdf_page, read_ledger_sheet
from app.engine.audit_ledger_rules import audit_ledger
from app.engine.audit_rules import dre_group, dre_name, validate_balance, validate_dre
from app.engine.balance_sheet_parser import (
    _apply_dc_indicator,
    _clean_code,
    _detect_column_indices,
    _normalize_classification,
    _read_spreadsheet_sheets,
)
from app.engine.document_ocr import (
    IMAGE_EXTENSIONS, IMAGE_WORKBOOKS, DocumentPage, ReviewRequired, line_words,
    make_review, read_image_pages, read_pdf_pages, review_pages,
)


AUDIT_EXTENSIONS = {".pdf", ".xls"} | IMAGE_WORKBOOKS | IMAGE_EXTENSIONS

_CLASSIFICATION = r"\d+(?:\.\d+)*"
_CLASSIFICATION_RE = re.compile(_CLASSIFICATION)
_PDF_MONEY = r"(?:[+\-−]?\d[\d.]*,\d{2}-?|\(\s*\d[\d.]*,\d{2}\s*\))(?:\s*[DC])?"
_DRE_TITLE = re.compile(r"\bdemonstracao (?:do|de) resultado\b|\bd\s*\.?\s*r\s*\.?\s*e\b")
_GROUP_LABELS = (
    ("Patrimônio Líquido", "C", r"patrimonio liquido\b|pl$"),
    ("Ativo", "D", r"ativo\b"),
    ("Passivo", "C", r"passivo\b"),
    ("Custos e Despesas", "D", r"custos? e despesas?\b"),
    ("Custos", "D", r"custos?\b"),
    ("Despesas", "D", r"despesas?\b"),
    ("Receitas", "C", r"receitas?\b"),
)


@dataclass(frozen=True)
class BalanceEntry:
    code: str
    classification: str
    description: str
    balance: Decimal | None
    nature: str | None
    source: str
    initial: Decimal | None
    debit: Decimal | None
    credit: Decimal | None
    has_code_column: bool

    @property
    def normalized_name(self) -> str:
        return _normalize(self.description)


def _group(description: str) -> tuple[str, str] | None:
    name = re.sub(r"^\(\s*[-+]\s*\)\s*", "", _normalize(description))
    name = re.sub(r"^(?:contas? de resultados?\s*[-–:]\s*|total (?:do |das? )?)", "", name)
    for label, nature, pattern in _GROUP_LABELS:
        if re.match(pattern, name):
            return label, nature
    return None


def _balance_entry(
    code: str, classification: str, description: str, value: Any, indicator: Any,
    signed_balances: bool, source: str,
    *, initial: Any = None, initial_dc: Any = None, debit: Any = None, credit: Any = None,
    has_code_column: bool = False,
) -> BalanceEntry:
    balance = _amount(value)
    nature = None
    if balance:
        signed = _apply_dc_indicator(balance, indicator)
        explicit = _normalize(indicator) in {"d", "db", "deb", "devedor", "c", "cr", "cred", "credor"}
        if signed_balances or explicit or re.search(r"[DC](?:[BR])?$", str(value).strip(), re.I):
            nature = "D" if signed > 0 else "C"
        balance = signed
    opening = _amount(initial)
    if opening is not None:
        opening = _apply_dc_indicator(opening, initial_dc)
    return BalanceEntry(code, classification, description, balance, nature, source,
                        opening, _amount(debit), _amount(credit), has_code_column)


def _audit_balance(entries: list[BalanceEntry], title: str, kind: str, chart: dict[str, str] | None) -> dict:
    by_class: dict[str, tuple[str, str] | None] = {}

    def inherited_group(path: str) -> tuple[str, str] | None:
        while path:
            if group := by_class.get(path):
                return group
            path = path.rpartition(".")[0]
        return None

    for row in sorted(entries, key=lambda entry: entry.classification.count(".")):
        if row.classification:
            own_group = _group(row.description)
            parent = inherited_group(row.classification.rpartition(".")[0])
            if parent is None or (own_group and (parent[0], own_group[0]) in {
                ("Passivo", "Patrimônio Líquido"),
                ("Custos e Despesas", "Custos"),
                ("Custos e Despesas", "Despesas"),
            }):
                by_class[row.classification] = own_group
            else:
                by_class[row.classification] = parent

    rows = []
    section = None
    for entry in entries:
        if entry.classification:
            group = by_class[entry.classification]
        else:
            section = _group(entry.description) or section
            group = section
        group_name, expected = group or (None, None)
        reason = None
        if entry.balance is None:
            status, reason = "indefinido", "Saldo final ausente ou ilegível."
        elif entry.balance == 0:
            status = "zerado"
        elif expected is None:
            status, reason = "indefinido", "Grupo contábil não identificado."
        elif entry.nature is None:
            status, reason = "indefinido", "O documento não informa a natureza D/C deste saldo."
        elif entry.nature == expected:
            status = "regular"
        else:
            status, reason = "divergente", "Saldo com natureza diferente da esperada para o grupo."
            if entry.description.startswith("(-)"):
                reason += " A descrição indica uma possível conta redutora."
        rows.append({
            "code": entry.code,
            "classification": entry.classification,
            "description": entry.description,
            "initial": entry.initial,
            "debit": entry.debit,
            "credit": entry.credit,
            "balance": entry.balance,
            "nature": entry.nature,
            "expected_nature": expected,
            "group": group_name,
            "status": status,
            "reason": reason,
            "source": entry.source,
        })
    declared_groups = []
    for entry in entries:
        declared = _group(entry.description)
        is_deferral = re.search(r"\b(antecipad\w*|diferid\w*|a apropriar)\b", entry.normalized_name)
        declared_groups.append(declared[0] if declared and not is_deferral else None)
    audit = validate_balance(entries, rows, chart, declared_groups)
    totals = audit.pop("totals")
    return {"kind": kind, "title": title, "rows": rows, "audit": audit, "totals": totals}


def _dre_amount(value: Any, indicator: Any = None) -> Decimal | None:
    amount = _amount(value)
    if amount is None:
        return None
    explicit = _normalize(indicator)
    if explicit not in {"d", "db", "deb", "devedor", "c", "cr", "cred", "credor"}:
        suffix = re.search(r"(?<=[\d)])\s*([DC])(?:[BR])?$", str(value).strip(), re.I)
        if suffix is None:
            return amount
        explicit = suffix[1]
    # The statement presents debits as deductions and credits as additions.
    return -_apply_dc_indicator(amount, explicit)


def _dre_line(description: str, balance: Any, total: Any, source: str, *,
              indent: int, balance_column: bool = True, indicator: Any = None) -> dict:
    saldo = _dre_amount(balance, indicator if balance_column else None)
    total_amount = _dre_amount(total, indicator if not balance_column else None)
    return {
        "description": description, "balance": saldo, "total": total_amount, "source": source,
        "_indent": indent, "_nature_amount": saldo if balance_column else total_amount,
    }


def _dre_report(title: str, rows: list[dict]) -> dict:
    # The Total column can repeat the subtotal of several preceding entries.
    # Only identified statement lines are used as totalizers.
    named_totals = (
        ("Receita bruta", r"(?:total d[ae] )?receita (?:operacional )?bruta"),
        ("Receita líquida", r"receita (?:operacional )?liquida"),
        ("Custos", r"(?:total (?:de |dos ))?custos(?: dos (?:produtos|servicos|bens) vendidos)?"),
        ("Resultado bruto", r"(?:lucro|prejuizo|resultado) bruto"),
        ("Despesas operacionais", r"(?:total das )?despesas operacionais"),
        ("Despesas financeiras", r"(?:total das )?despesas financeiras"),
        ("Receitas financeiras", r"(?:total das )?receitas financeiras"),
        ("Resultado operacional", r"(?:lucro|prejuizo|resultado) operacional"),
        ("Resultado do exercício", r"(?:lucro|prejuizo|resultado)(?: liquido)? (?:do|no) (?:exercicio|periodo)|resultado liquido"),
    )
    names = [dre_name(row["description"]) for row in rows]
    totals = []
    for label, pattern in named_totals:
        matches = [index for index, name in enumerate(names) if re.fullmatch(pattern, name)]
        values = {
            rows[i]["total"] if rows[i]["total"] is not None else rows[i]["balance"]
            for i in matches
        } - {None}
        if not values and len(matches) == 1 and label in {"Custos", "Despesas financeiras", "Receitas financeiras"}:
            details = []
            for row in rows[matches[0] + 1:]:
                if row["balance"] is None:
                    break
                details.append(row["balance"])
            if details:
                values.add(sum(details, Decimal(0)))
        if len(values) == 1:
            totals.append({"label": label, "value": values.pop()})
    audit = validate_dre(rows, names)
    for row in rows:
        row.pop("_indent")
        row.pop("_nature_amount")
    return {"kind": "dre", "title": title, "rows": rows, "audit": audit, "totals": totals}


def _sheet_reports(path: Path, chart: dict[str, str] | None) -> list[dict]:
    reports = []
    for name, rows in _read_spreadsheet_sheets(str(path)):
        ledger = read_ledger_sheet(rows)
        if ledger is not None:
            if ledger.entries:
                reports.append(audit_ledger(ledger, name, chart))
            continue
        context = _normalize(" ".join([name, *(" ".join(str(v or "") for v in r) for r in rows[:8])]))
        is_dre = bool(_DRE_TITLE.search(context))
        is_balanco = "balanco patrimonial" in context
        for index, row in enumerate(rows):
            headers = [_normalize(cell) for cell in row]
            if is_dre:
                if "descricao" in headers and ("saldo" in headers or "total" in headers):
                    report_rows = _sheet_dre(rows, index, headers)
                    if any(item["balance"] is not None or item["total"] is not None for item in report_rows):
                        reports.append(_dre_report(name, report_rows))
                    break
                continue
            columns, subheader = _detect_column_indices(row, rows[index + 1] if index + 1 < len(rows) else None)
            if is_balanco and "current" not in columns and "saldo" in headers:
                columns["current"] = headers.index("saldo")
            if "description" not in columns or "current" not in columns:
                continue
            if "classification" not in columns and not is_balanco:
                continue
            entries = _sheet_balance(rows, index + 1 + int(subheader), columns, is_balanco)
            if any(entry.balance is not None for entry in entries):
                reports.append(_audit_balance(entries, name, "balanco" if is_balanco else "balancete", chart))
                break
    return reports


def _end_of_table(text: str) -> bool:
    return _normalize(text).startswith(("resumo do balancete", "sistema licenciado", "reg. no crc", "cpf:", "_____"))


def _sheet_balance(rows: list[list], start: int, columns: dict, is_balanco: bool) -> list[BalanceEntry]:
    entries = []
    saldo = columns["current"]
    signed_balances = not is_balanco or {"debit", "credit"} <= columns.keys()
    for index, row in enumerate(rows[start:], start + 1):
        description = " ".join(str(_cell(row, columns["description"]) or "").split())
        if _end_of_table(str(_cell(row, 0) or "")) or _normalize(description) == "total geral":
            break
        classification = _normalize_classification(_cell(row, columns.get("classification")))
        code = _clean_code(_cell(row, columns.get("code")))
        value = _cell(row, saldo)
        if not _CLASSIFICATION_RE.fullmatch(classification):
            classification = ""
        if not description or not (classification or code.isdecimal() or _amount(value) is not None
                                   or (is_balanco and _group(description))):
            continue
        initial_col = columns.get("initial")
        entries.append(_balance_entry(
            code, classification, description, value, _cell(row, saldo + 1),
            signed_balances, f"Linha {index}",
            initial=_cell(row, initial_col), initial_dc=_cell(row, initial_col + 1) if initial_col is not None else None,
            debit=_cell(row, columns.get("debit")), credit=_cell(row, columns.get("credit")),
            has_code_column="code" in columns,
        ))
    return entries


def _sheet_dre(rows: list[list], header: int, columns: list[str]) -> list[dict]:
    description = columns.index("descricao")
    balance = columns.index("saldo") if "saldo" in columns else None
    total = columns.index("total") if "total" in columns else None
    first_amount = min(column for column in (balance, total) if column is not None)
    indicator = next((i for i, label in enumerate(columns) if label in {"d/c", "d / c", "dc", "natureza"}), None)
    entries = []
    for index, row in enumerate(rows[header + 1:], header + 2):
        labels = [(i, str(cell)) for i, cell in enumerate(row[description:first_amount]) if _normalize(cell)]
        if not labels:
            continue
        label = " ".join(value.strip() for _, value in labels)
        if _end_of_table(label):
            break
        column, first_label = labels[0]
        indent = 100 * column + len(first_label) - len(first_label.lstrip())
        entry = _dre_line(
            label, _cell(row, balance), _cell(row, total), f"Linha {index}",
            indent=indent, balance_column=balance is not None, indicator=_cell(row, indicator),
        )
        if dre_group(dre_name(label)) or entry["balance"] is not None or entry["total"] is not None:
            entries.append(entry)
    return entries


def _layout_reports(pages: list[DocumentPage], chart: dict[str, str] | None) -> list[dict]:
    balance_entries = []
    dre_entries = []
    ledger = LedgerReader()
    is_balanco = False
    for page in pages:
        lines = page.lines
        if read_ledger_pdf_page(ledger, lines, page.label):
            continue
        for index, line in enumerate(lines):
            text = _normalize(line["text"])
            if text.startswith("balanco patrimonial"):
                is_balanco = True
            if not text.startswith(("codigo", "classificacao", "descricao", "conta")) or "saldo" not in text:
                continue
            data = lines[index + 1:]
            if "classificacao" in text or (is_balanco and "descricao" in text):
                balance_entries.extend(_pdf_balance(data, text, page.label, is_balanco))
                break
            if re.fullmatch(r"descricao saldo total", text):
                dre_entries.extend(_pdf_dre(data, line, page.label))
                break
    reports = []
    if any(entry.balance is not None for entry in balance_entries):
        reports.append(_audit_balance(balance_entries, "", "balanco" if is_balanco else "balancete", chart))
    if any(item["balance"] is not None or item["total"] is not None for item in dre_entries):
        reports.append(_dre_report("", dre_entries))
    if ledger.entries:
        reports.append(audit_ledger(ledger, "", chart))
    return reports


def _pdf_balance(lines: list[dict], header: str, source: str, is_balanco: bool) -> list[BalanceEntry]:
    prefix = ""
    if header.startswith("codigo"):
        prefix += r"(?P<code>\d+)\s+"
    if "classificacao" in header:
        cls = rf"(?P<classification>{_CLASSIFICATION})\s+"
        prefix += rf"(?:{cls})?" if prefix else cls
    headings = [(header.index(term), key) for term, key in (
        ("saldo anterior", "initial"), ("debito", "debit"), ("credito", "credit"),
    ) if term in header]
    movements = "".join(rf"\s+(?P<{key}>{_PDF_MONEY})" for _, key in sorted(headings))
    values = re.compile(rf"^(?P<description>.+?){movements}\s+(?P<balance>{_PDF_MONEY})$", re.I)
    entry_prefix = re.compile(rf"^{prefix}")
    entries = []
    for line in lines:
        original = line["text"].strip()
        if _end_of_table(original):
            break
        start = entry_prefix.match(original)
        if start is None:
            continue
        fields = start.groupdict()
        body = original[start.end():]
        row = values.fullmatch(body)
        if row is None and not fields and not _group(body):
            continue
        amounts = row.groupdict() if row else {}
        entries.append(_balance_entry(
            fields.get("code") or "", fields.get("classification") or "",
            amounts.get("description", body), amounts.get("balance"),
            None, not is_balanco or bool(headings), source,
            initial=amounts.get("initial"), debit=amounts.get("debit"), credit=amounts.get("credit"),
            has_code_column="code" in fields,
        ))
    return entries


def _pdf_dre(lines: list[dict], header: dict, source: str) -> list[dict]:
    words = {_normalize(word["text"]): word for word in line_words(header)}
    if "saldo" not in words or "total" not in words:
        return []
    saldo, total = words["saldo"], words["total"]
    half_gap = (total["x1"] - saldo["x1"]) / 2
    entries = []
    for line in lines:
        if _end_of_table(line["text"]):
            break
        description, balance, totals = [], [], []
        origin = None
        for word in line_words(line, x_tolerance=1.5):
            if word["x1"] > saldo["x1"] + half_gap:
                totals.append(word["text"])
            elif word["x1"] > saldo["x1"] - half_gap:
                balance.append(word["text"])
            else:
                if origin is None:
                    origin = word["x0"]
                description.append(word["text"])
        if origin is None:
            continue
        label = " ".join(description)
        entry = _dre_line(label, " ".join(balance), " ".join(totals), source, indent=round(origin / 3))
        if dre_group(dre_name(label)) or entry["balance"] is not None or entry["total"] is not None:
            entries.append(entry)
    return entries


def read_reference_chart(path: Path) -> dict[str, str]:
    chart = {}
    for _, rows in _read_spreadsheet_sheets(str(path)):
        for index, row in enumerate(rows):
            columns, _ = _detect_column_indices(row)
            if not {"code", "classification"} <= columns.keys():
                continue
            for entry in rows[index + 1:]:
                if _end_of_table(str(_cell(entry, 0) or "")):
                    break
                code = _clean_code(_cell(entry, columns["code"]))
                classification = _normalize_classification(_cell(entry, columns["classification"]))
                if code and _CLASSIFICATION_RE.fullmatch(classification):
                    if code in chart and chart[code] != classification:
                        raise AuditDocumentError(f"O plano de contas atribui mais de uma classificação ao código {code}.")
                    chart[code] = classification
            break
    if not chart:
        raise AuditDocumentError("O plano de contas deve ter colunas de Código e Classificação preenchidas.")
    return chart


def audit_document(
    path: Path, chart_path: Path | None = None, *, require_review: bool = False, scan_review: str | None = None,
) -> dict:
    chart = read_reference_chart(chart_path) if chart_path else None
    suffix = path.suffix.lower()
    reports = []
    pages = []
    if scan_review:
        pages = review_pages(path, scan_review)
    elif suffix == ".pdf":
        pages = read_pdf_pages(path)
    elif suffix in IMAGE_EXTENSIONS:
        pages = read_image_pages(path)
    else:
        try:
            reports = _sheet_reports(path, chart)
        except ValueError:
            if suffix not in IMAGE_WORKBOOKS or not (pages := read_image_pages(path)):
                raise
        else:
            if not reports and suffix in IMAGE_WORKBOOKS:
                pages = read_image_pages(path)
    if pages:
        if require_review and not scan_review and any(page.scanned for page in pages):
            raise ReviewRequired(make_review(path, pages))
        reports = _layout_reports(pages, chart)
    if not reports:
        raise AuditDocumentError("Não foram encontrados dados de balancete, balanço patrimonial, DRE ou Livro Razão neste arquivo.")
    return {"reports": reports}
