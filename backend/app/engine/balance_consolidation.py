"""
CONCILIA AI - Consolidação de Balanço / Balancetes Multi-Empresa
Recebe 2+ balancetes/balanços (Excel ou PDF), unifica as linhas com código e descrição iguais
somando seus valores (Saldo Anterior, Débito, Crédito e Saldo Final), e lista as demais contas
preservando o detalhamento por empresa e a hierarquia contábil.
"""

from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.engine.audit_documents import audit_document
from app.engine.audit_input import normalize as _normalize

ZERO = Decimal("0.00")
CENT = Decimal("0.01")


def _dec(val: Any) -> Decimal:
    if val is None or val == "":
        return ZERO
    try:
        return Decimal(str(val)).quantize(CENT, rounding=ROUND_HALF_UP)
    except Exception:
        return ZERO


def _clean_company_label(filename: str, report_title: str = "") -> str:
    stem = Path(filename or "Empresa").stem
    stem = re.sub(r"[_-]+", " ", stem).strip()
    stem = re.sub(r"\s+", " ", stem)
    return stem[:60] if stem else "Empresa"


def _classification_sort_key(classification: str, code: str, order: int) -> Tuple[int, Tuple[int, ...], str, int]:
    cls = (classification or "").strip()
    if cls and re.fullmatch(r"\d+(?:\.\d+)*", cls):
        parts = tuple(int(p) for p in cls.split("."))
        return (0, parts, code or "", order)
    cd = (code or "").strip()
    if cd and cd.isdigit():
        return (1, (int(cd),), cd, order)
    return (2, (), cd or cls, order)


def _group_key(code: str, classification: str, description: str) -> Tuple[str, str]:
    """
    Unification key per business rule:
    Unify lines with the SAME code (or classification when no code) AND normalized description.
    """
    code_clean = re.sub(r"\s+", "", (code or "").strip()).lstrip("0") or (code or "").strip()
    cls_clean = re.sub(r"\s+", "", (classification or "").strip())
    id_part = code_clean if code_clean else cls_clean
    desc_part = re.sub(r"\s+", " ", _normalize(description or "")).strip()
    return (id_part, desc_part)


def _is_total_or_header_row(row: Dict[str, Any]) -> bool:
    desc_norm = _normalize(row.get("description") or "")
    if not desc_norm:
        return True
    if desc_norm.startswith("total ") or desc_norm in {"total", "total geral", "totais"}:
        return True
    return False


def consolidate_balance_files(file_specs: List[Tuple[str, str]]) -> Dict[str, Any]:
    """
    Consolidates multiple balancetes / balanços [(tmp_path, original_filename), ...].
    - Unifies rows with identical (code, description) (or (classification, description) if no code),
      summing initial, debit, credit, and final balance.
    - Lists all remaining non-matching rows individually.
    - Preserves per-company amounts for side-by-side comparison.
    """
    if len(file_specs) < 1:
        raise ValueError("Envie ao menos um balancete ou balanço para consolidar.")

    companies: List[Dict[str, Any]] = []
    used_labels: Dict[str, int] = {}

    # Ordered dict of unified accounts keyed by (code/cls, normalized_desc)
    accounts: Dict[Tuple[str, str], Dict[str, Any]] = {}
    seq_order = 0

    for tmp_path, orig_name in file_specs:
        parsed = audit_document(Path(tmp_path), require_review=False)
        reports = parsed.get("reports") or []

        # Prefer balancete/balanco reports; fallback to any report with rows
        selected_reports = [r for r in reports if r.get("kind") in ("balancete", "balanco")]
        if not selected_reports:
            selected_reports = [r for r in reports if r.get("rows")]

        base_label = _clean_company_label(orig_name)
        count = used_labels.get(base_label, 0) + 1
        used_labels[base_label] = count
        company_label = base_label if count == 1 else f"{base_label} ({count})"

        company_rows_count = 0
        company_totals: Dict[str, Decimal] = {}

        for rep in selected_reports:
            for t in rep.get("totals") or []:
                lbl = str(t.get("label") or "").strip()
                if lbl:
                    company_totals[lbl] = company_totals.get(lbl, ZERO) + _dec(t.get("value"))

            for row in rep.get("rows") or []:
                if _is_total_or_header_row(row):
                    continue
                code = str(row.get("code") or "").strip()
                classification = str(row.get("classification") or "").strip()
                description = str(row.get("description") or "").strip()
                if not description:
                    continue

                initial = _dec(row.get("initial"))
                debit = _dec(row.get("debit"))
                credit = _dec(row.get("credit"))
                balance = _dec(row.get("balance"))
                group = str(row.get("group") or "").strip() or "Outros"
                is_synthetic = bool(row.get("is_synthetic") or row.get("status") == "sintetica")

                key = _group_key(code, classification, description)
                company_rows_count += 1

                if key not in accounts:
                    seq_order += 1
                    accounts[key] = {
                        "order": seq_order,
                        "code": code,
                        "classification": classification,
                        "description": description,
                        "group": group,
                        "is_synthetic": is_synthetic,
                        "initial": ZERO,
                        "debit": ZERO,
                        "credit": ZERO,
                        "balance": ZERO,
                        "companies": [],
                        "by_company": {},
                    }

                acc = accounts[key]
                # Keep best classification / code / group metadata if previously blank
                if not acc["classification"] and classification:
                    acc["classification"] = classification
                if not acc["code"] and code:
                    acc["code"] = code
                if acc["group"] == "Outros" and group != "Outros":
                    acc["group"] = group
                if is_synthetic:
                    acc["is_synthetic"] = True

                acc["initial"] += initial
                acc["debit"] += debit
                acc["credit"] += credit
                acc["balance"] += balance

                if company_label not in acc["companies"]:
                    acc["companies"].append(company_label)
                acc["by_company"][company_label] = acc["by_company"].get(company_label, ZERO) + balance

        companies.append({
            "label": company_label,
            "filename": orig_name,
            "rows_count": company_rows_count,
            "totals": {k: float(v) for k, v in company_totals.items()},
        })

    if not accounts:
        raise ValueError("Nenhuma conta contábil válida foi encontrada nos arquivos enviados.")

    sorted_accounts = sorted(
        accounts.values(),
        key=lambda a: _classification_sort_key(a["classification"], a["code"], a["order"]),
    )

    company_labels = [c["label"] for c in companies]
    rows_out: List[Dict[str, Any]] = []
    unified_count = 0
    exclusive_count = 0

    total_initial = ZERO
    total_debit = ZERO
    total_credit = ZERO

    # Aggregate group totals across companies (from parsed report totals when available)
    group_totals_map: Dict[str, Decimal] = {}
    for comp in companies:
        for lbl, val in comp["totals"].items():
            group_totals_map[lbl] = group_totals_map.get(lbl, ZERO) + _dec(val)

    for acc in sorted_accounts:
        n_comp = len(acc["companies"])
        is_unified = n_comp > 1
        if is_unified:
            unified_count += 1
        else:
            exclusive_count += 1

        bal = acc["balance"]
        nature = "D" if bal > ZERO else ("C" if bal < ZERO else "-")

        if not acc["is_synthetic"]:
            total_initial += acc["initial"]
            total_debit += acc["debit"]
            total_credit += acc["credit"]

        by_company_float = {
            lbl: float(acc["by_company"].get(lbl, ZERO))
            for lbl in company_labels
        }

        rows_out.append({
            "code": acc["code"],
            "classification": acc["classification"],
            "description": acc["description"],
            "group": acc["group"],
            "is_synthetic": acc["is_synthetic"],
            "status": "UNIFICADA" if is_unified else "EXCLUSIVA",
            "companies_count": n_comp,
            "companies": acc["companies"],
            "initial": float(acc["initial"]),
            "debit": float(acc["debit"]),
            "credit": float(acc["credit"]),
            "balance": float(bal),
            "nature": nature,
            "by_company": by_company_float,
        })

    group_totals = [{"label": k, "value": float(v)} for k, v in group_totals_map.items()]
    groups_present = sorted({r["group"] for r in rows_out if r["group"]})

    return {
        "companies": companies,
        "company_labels": company_labels,
        "summary": {
            "companies_count": len(companies),
            "total_accounts": len(rows_out),
            "unified_accounts": unified_count,
            "exclusive_accounts": exclusive_count,
            "total_initial": float(total_initial),
            "total_debit": float(total_debit),
            "total_credit": float(total_credit),
        },
        "group_totals": group_totals,
        "groups": groups_present,
        "rows": rows_out,
    }


def export_balance_consolidation_to_excel(result: Dict[str, Any], out_path: str) -> str:
    """
    Exports consolidated balance sheet to a clean multi-sheet Excel workbook:
    1. Balanco Consolidado (all rows + per-company columns)
    2. Contas Unificadas (accounts merged across 2+ companies)
    3. Contas Exclusivas (accounts present in only 1 company)
    4. Resumo Empresas (summary per attached company)
    """
    wb = openpyxl.Workbook()
    company_labels: List[str] = list(result.get("company_labels") or [])
    rows: List[Dict[str, Any]] = list(result.get("rows") or [])
    companies: List[Dict[str, Any]] = list(result.get("companies") or [])

    navy_fill = PatternFill("solid", fgColor="1E3A5F")
    emerald_fill = PatternFill("solid", fgColor="E6F4EA")
    amber_fill = PatternFill("solid", fgColor="FEF7E0")
    synth_fill = PatternFill("solid", fgColor="F1F5F9")
    total_fill = PatternFill("solid", fgColor="E2E8F0")

    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    bold_font = Font(name="Calibri", size=10, bold=True, color="0F172A")
    regular_font = Font(name="Calibri", size=10, color="1E293B")
    green_font = Font(name="Calibri", size=10, bold=True, color="137333")
    amber_font = Font(name="Calibri", size=10, bold=True, color="B06000")

    thin_border = Border(
        left=Side(style="thin", color="CBD5E1"),
        right=Side(style="thin", color="CBD5E1"),
        top=Side(style="thin", color="CBD5E1"),
        bottom=Side(style="thin", color="CBD5E1"),
    )

    money_fmt = "#,##0.00"

    def write_accounts_sheet(ws, title: str, subset: List[Dict[str, Any]]):
        ws.title = title
        headers = [
            "Classificação",
            "Código",
            "Descrição",
            "Grupo",
            "Tipo Consolidação",
            "Empresas",
            "Saldo Anterior",
            "Débitos",
            "Créditos",
            "Saldo Consolidado",
            "Nat.",
            *company_labels,
        ]
        ws.append(headers)
        for col_idx in range(1, len(headers) + 1):
            c = ws.cell(row=1, column=col_idx)
            c.fill = navy_fill
            c.font = header_font
            c.alignment = Alignment(horizontal="center" if col_idx != 3 else "left", vertical="center", wrap_text=True)
            c.border = thin_border
        ws.row_dimensions[1].height = 26

        for r_idx, item in enumerate(subset, start=2):
            is_unified = item.get("status") == "UNIFICADA"
            is_synth = bool(item.get("is_synthetic"))
            origin_label = (
                f"Unificada ({item.get('companies_count', 0)} empresas)"
                if is_unified
                else f"Exclusiva ({(item.get('companies') or [''])[0]})"
            )
            by_comp = item.get("by_company") or {}
            vals = [
                item.get("classification") or "",
                item.get("code") or "",
                item.get("description") or "",
                item.get("group") or "",
                origin_label,
                ", ".join(item.get("companies") or []),
                float(item.get("initial") or 0),
                float(item.get("debit") or 0),
                float(item.get("credit") or 0),
                float(item.get("balance") or 0),
                item.get("nature") or "-",
                *[float(by_comp.get(lbl, 0.0)) for lbl in company_labels],
            ]
            ws.append(vals)
            for col_idx in range(1, len(vals) + 1):
                cell = ws.cell(row=r_idx, column=col_idx)
                cell.border = thin_border
                if is_synth:
                    cell.fill = synth_fill
                    cell.font = bold_font
                else:
                    cell.font = regular_font

                if col_idx == 5:
                    cell.fill = emerald_fill if is_unified else amber_fill
                    cell.font = green_font if is_unified else amber_font
                    cell.alignment = Alignment(horizontal="center", vertical="center")
                elif col_idx in (1, 2, 11):
                    cell.alignment = Alignment(horizontal="center", vertical="center")
                elif col_idx in (7, 8, 9, 10) or col_idx >= 12:
                    cell.number_format = money_fmt
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                else:
                    cell.alignment = Alignment(horizontal="left", vertical="center")

        # Column widths
        widths = [18, 12, 46, 18, 24, 30, 16, 16, 16, 18, 8] + [18] * len(company_labels)
        for i, w in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.freeze_panes = "A2"
        if subset:
            ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(subset) + 1}"

    ws_all = wb.active
    write_accounts_sheet(ws_all, "Balanco Consolidado", rows)

    unified_rows = [r for r in rows if r.get("status") == "UNIFICADA"]
    exclusive_rows = [r for r in rows if r.get("status") != "UNIFICADA"]
    write_accounts_sheet(wb.create_sheet(), "Contas Unificadas", unified_rows)
    write_accounts_sheet(wb.create_sheet(), "Contas Exclusivas", exclusive_rows)

    # Resumo Empresas sheet
    ws_res = wb.create_sheet("Resumo Empresas")
    total_labels = [t["label"] for t in (result.get("group_totals") or [])]
    res_headers = ["Empresa", "Arquivo Original", "Contas Lidas", *total_labels]
    ws_res.append(res_headers)
    for col_idx in range(1, len(res_headers) + 1):
        c = ws_res.cell(row=1, column=col_idx)
        c.fill = navy_fill
        c.font = header_font
        c.alignment = Alignment(horizontal="center" if col_idx >= 3 else "left", vertical="center")
        c.border = thin_border
    ws_res.row_dimensions[1].height = 24

    for idx, comp in enumerate(companies, start=2):
        ct = comp.get("totals") or {}
        row_vals = [
            comp.get("label") or "",
            comp.get("filename") or "",
            int(comp.get("rows_count") or 0),
            *[float(ct.get(lbl, 0.0)) for lbl in total_labels],
        ]
        ws_res.append(row_vals)
        for col_idx in range(1, len(row_vals) + 1):
            c = ws_res.cell(row=idx, column=col_idx)
            c.border = thin_border
            c.font = regular_font
            if col_idx >= 4:
                c.number_format = money_fmt
                c.alignment = Alignment(horizontal="right", vertical="center")
            elif col_idx == 3:
                c.alignment = Alignment(horizontal="center", vertical="center")

    # Consolidated total row in Resumo Empresas
    tot_row_idx = len(companies) + 2
    gt_map = {t["label"]: float(t.get("value") or 0) for t in (result.get("group_totals") or [])}
    summary = result.get("summary") or {}
    ws_res.append([
        "CONSOLIDADO TOTAL",
        f"{summary.get('unified_accounts', 0)} unificadas / {summary.get('exclusive_accounts', 0)} exclusivas",
        int(summary.get("total_accounts") or 0),
        *[gt_map.get(lbl, 0.0) for lbl in total_labels],
    ])
    for col_idx in range(1, len(res_headers) + 1):
        c = ws_res.cell(row=tot_row_idx, column=col_idx)
        c.fill = total_fill
        c.font = bold_font
        c.border = thin_border
        if col_idx >= 4:
            c.number_format = money_fmt
            c.alignment = Alignment(horizontal="right", vertical="center")
        elif col_idx == 3:
            c.alignment = Alignment(horizontal="center", vertical="center")

    for i, w in enumerate([28, 36, 15] + [18] * len(total_labels), start=1):
        ws_res.column_dimensions[get_column_letter(i)].width = w
    ws_res.freeze_panes = "A2"

    wb.save(out_path)
    return out_path
