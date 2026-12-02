"""
MARIA DO BOLO — Conversão de Extrato DTM (Extrato de Movimentação - Sintético PDF)
para Excel padronizado (DATA | HISTÓRICO | VALOR | SALDO) + Conferência Diária com Extrato Bancário.

Regras:
- DATA: coluna Data (DD/MM/YYYY)
- HISTÓRICO: "PAGAMENTO " quando for débito (negativo) ou "RECEBIMENTO " quando for crédito (positivo)
             + Descrição + Observação (quando preenchida)
- VALOR: Crédito (positivo) ou Débito (negativo) em uma única coluna
- SALDO: coluna Saldo do relatório
- Conferência opcional: compara totais diários contra extrato bancário (.pdf, .xlsx, .xls, .csv)
  e gera abas Conferência + Itens Divergentes no Excel exportado.
"""

from __future__ import annotations

import os
import re
from collections import defaultdict
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

import openpyxl
import pdfplumber
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.engine.elyon_processor import (
    _extract_extrato_from_pdf,
    _extract_extrato_rows,
    _read_all_sheets,
)

_DATE_DMY_RE = re.compile(r"^(\d{2})[-/](\d{2})[-/](\d{4})$")
_MONEY_RE = re.compile(r"^-?\d{1,3}(?:\.\d{3})*,\d{2}$")


def _parse_br_money(token: str) -> Optional[float]:
    s = str(token or "").strip()
    if not _MONEY_RE.match(s):
        return None
    try:
        return round(float(s.replace(".", "").replace(",", ".")), 2)
    except ValueError:
        return None


def _group_words_into_lines(words: List[Dict[str, Any]], y_tol: float = 3.0) -> List[List[Dict[str, Any]]]:
    """Groups pdfplumber words into visual horizontal lines sorted left-to-right."""
    if not words:
        return []
    sorted_words = sorted(words, key=lambda w: (round(float(w["top"]), 1), float(w["x0"])))
    lines: List[List[Dict[str, Any]]] = []
    cur_line: List[Dict[str, Any]] = [sorted_words[0]]
    cur_top = float(sorted_words[0]["top"])
    for w in sorted_words[1:]:
        if abs(float(w["top"]) - cur_top) <= y_tol:
            cur_line.append(w)
        else:
            cur_line.sort(key=lambda item: float(item["x0"]))
            lines.append(cur_line)
            cur_line = [w]
            cur_top = float(w["top"])
    if cur_line:
        cur_line.sort(key=lambda item: float(item["x0"]))
        lines.append(cur_line)
    return lines


def _detect_column_boundaries(lines: List[List[Dict[str, Any]]]) -> Optional[Dict[str, float]]:
    """Finds x0 positions of the DTM header columns on a page."""
    for line in lines[:8]:
        joined = " ".join(w["text"] for w in line).lower()
        if "data" in joined and ("descri" in joined) and ("crédito" in joined or "credito" in joined) and "saldo" in joined:
            bounds: Dict[str, float] = {}
            for w in line:
                t = w["text"].strip().lower()
                x0 = float(w["x0"])
                x1 = float(w["x1"])
                if t == "data" and "data" not in bounds:
                    bounds["data"] = x0
                elif t == "conta" and "conta" not in bounds:
                    bounds["conta"] = x0
                elif t == "nome" and "loja" not in bounds:
                    bounds["loja"] = x0
                elif t.startswith("descri") and "descricao" not in bounds:
                    bounds["descricao"] = x0
                elif t.startswith("observa") and "observacao" not in bounds:
                    bounds["observacao"] = x0
                elif (t.startswith("crédit") or t.startswith("credit")) and "credito" not in bounds:
                    bounds["credito"] = x0
                    bounds["credito_x1"] = x1
                elif (t.startswith("débit") or t.startswith("debit")) and "debito" not in bounds:
                    bounds["debito"] = x0
                    bounds["debito_x1"] = x1
                elif t == "saldo" and "saldo" not in bounds:
                    bounds["saldo"] = x0
                    bounds["saldo_x1"] = x1
            if "descricao" in bounds and "saldo" in bounds:
                return bounds
    return None


def parse_maria_do_bolo_pdf(pdf_path: str) -> Dict[str, Any]:
    """Parses a DTM 'Extrato de Movimentação - Sintético' PDF for Maria do Bolo."""
    rows: List[Dict[str, Any]] = []
    saldo_inicial: Optional[float] = None
    conta_header = ""
    periodo_header = ""
    loja_name = ""

    last_bounds: Optional[Dict[str, float]] = None

    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            words = page.extract_words(keep_blank_chars=False, use_text_flow=False) or []
            if not words:
                continue
            lines = _group_words_into_lines(words, y_tol=3.0)

            # Extract header metadata from top lines
            for ln in lines[:4]:
                txt = " ".join(w["text"] for w in ln)
                if not conta_header and "conta:" in txt.lower():
                    m_conta = re.search(r"Conta:\s*(.+?)(?:\s*-\s*Data In[ií]cio:|$)", txt, re.IGNORECASE)
                    if m_conta:
                        conta_header = m_conta.group(1).strip()
                    m_per = re.search(r"Data In[ií]cio:\s*([\d/-]+)\s*Data Final:\s*([\d/-]+)", txt, re.IGNORECASE)
                    if m_per:
                        periodo_header = f"{m_per.group(1)} a {m_per.group(2)}"

            bounds = _detect_column_boundaries(lines)
            if bounds:
                last_bounds = bounds
            else:
                # Skip summary-only pages (like p.11 "Nome Loja | Crédito | Débito | Resultado")
                top_text = " ".join(" ".join(w["text"] for w in ln) for ln in lines[:6]).lower()
                if "resultado" in top_text and "descri" not in top_text:
                    continue
                bounds = last_bounds

            if not bounds:
                continue

            desc_x = bounds["descricao"] - 3.0
            obs_x = bounds.get("observacao", desc_x + 120.0) - 3.0
            # Numbers in Crédito/Débito/Saldo are right-aligned under their header x1
            cred_x0 = bounds.get("credito", obs_x + 140.0) - 35.0
            deb_x0 = bounds.get("debito", cred_x0 + 60.0) - 35.0
            saldo_x0 = bounds.get("saldo", deb_x0 + 60.0) - 35.0

            for line in lines:
                line_text = " ".join(w["text"] for w in line).strip()
                if not line_text:
                    continue
                low = line_text.lower()
                if low.startswith("saldo inicial"):
                    # Last money token on the line is saldo inicial
                    for w in reversed(line):
                        val = _parse_br_money(w["text"])
                        if val is not None:
                            saldo_inicial = val
                            break
                    continue

                first_tok = line[0]["text"].strip()
                m_dt = _DATE_DMY_RE.match(first_tok)
                if not m_dt:
                    continue

                dd, mm, yyyy = m_dt.group(1), m_dt.group(2), m_dt.group(3)
                date_iso = f"{yyyy}-{mm}-{dd}"
                date_br = f"{dd}/{mm}/{yyyy}"

                # Separate numeric tokens on the right from text columns
                loja_tokens: List[str] = []
                desc_tokens: List[str] = []
                obs_tokens: List[str] = []
                cred_val: Optional[float] = None
                deb_val: Optional[float] = None
                saldo_val: Optional[float] = None

                # Collect money tokens positioned at or after cred_x0
                money_candidates: List[Tuple[float, float]] = []
                for w in line[1:]:
                    wx0 = float(w["x0"])
                    wx1 = float(w["x1"])
                    wt = w["text"].strip()
                    mval = _parse_br_money(wt)
                    if mval is not None and wx1 >= cred_x0:
                        money_candidates.append((wx1, mval))
                    elif wx0 >= obs_x and wx0 < cred_x0:
                        obs_tokens.append(wt)
                    elif wx0 >= desc_x and wx0 < obs_x:
                        desc_tokens.append(wt)
                    elif "loja" in bounds and wx0 >= (bounds["loja"] - 3.0) and wx0 < desc_x:
                        loja_tokens.append(wt)

                if not loja_name and loja_tokens:
                    loja_name = " ".join(loja_tokens).strip()

                # Assign money candidates: rightmost is always Saldo, previous is Crédito or Débito
                if len(money_candidates) >= 2:
                    money_candidates.sort(key=lambda item: item[0])
                    saldo_val = money_candidates[-1][1]
                    mov_x1, mov_val = money_candidates[-2]
                    # Determine credit vs debit by sign first, then by x-position
                    if mov_val < 0:
                        deb_val = mov_val
                    elif mov_x1 >= deb_x0 and bounds.get("debito_x1") and abs(mov_x1 - bounds["debito_x1"]) < abs(mov_x1 - bounds.get("credito_x1", 0)):
                        deb_val = -abs(mov_val)
                    else:
                        cred_val = abs(mov_val)
                elif len(money_candidates) == 1:
                    mov_val = money_candidates[0][1]
                    if mov_val < 0:
                        deb_val = mov_val
                    else:
                        cred_val = mov_val

                if cred_val is None and deb_val is None:
                    continue

                if deb_val is not None:
                    amount = -abs(deb_val)
                    origin = "PAGAMENTO"
                else:
                    amount = abs(cred_val or 0.0)
                    origin = "RECEBIMENTO"

                descricao = " ".join(desc_tokens).strip()
                observacao = " ".join(obs_tokens).strip()
                parts = [p for p in [descricao, observacao] if p]
                detail = " - ".join(parts) if parts else ""
                history = f"{origin} {detail}".strip()

                rows.append(
                    {
                        "date": date_iso,
                        "date_br": date_br,
                        "history": history,
                        "descricao": descricao,
                        "observacao": observacao,
                        "origin": origin,
                        "amount": round(amount, 2),
                        "saldo": round(saldo_val, 2) if saldo_val is not None else None,
                    }
                )

    if not rows:
        raise ValueError(
            "Não foram encontrados lançamentos no PDF enviado. "
            "Verifique se o arquivo é o 'Extrato de Movimentação - Sintético' (DTM) da Maria do Bolo."
        )

    total_creditos = round(sum(r["amount"] for r in rows if r["amount"] > 0), 2)
    total_debitos = round(sum(r["amount"] for r in rows if r["amount"] < 0), 2)
    resultado_liquido = round(total_creditos + total_debitos, 2)
    saldo_final = rows[-1]["saldo"] if rows[-1]["saldo"] is not None else (
        round((saldo_inicial or 0.0) + resultado_liquido, 2)
    )

    return {
        "conta": conta_header,
        "periodo": periodo_header,
        "loja": loja_name or "MARIA DO BOLO",
        "saldo_inicial": saldo_inicial,
        "saldo_final": saldo_final,
        "rows": rows,
        "summary": {
            "total_rows": len(rows),
            "count_recebimentos": sum(1 for r in rows if r["amount"] > 0),
            "count_pagamentos": sum(1 for r in rows if r["amount"] < 0),
            "total_creditos": total_creditos,
            "total_debitos": total_debitos,
            "resultado_liquido": resultado_liquido,
            "saldo_inicial": saldo_inicial,
            "saldo_final": saldo_final,
        },
    }


def _reconcile_daily_with_extrato(
    relatorio_rows: List[Dict[str, Any]],
    extrato_path: str,
    extrato_filename: str,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    """Compares daily net totals of Maria do Bolo rows against an attached bank statement."""
    ext = os.path.splitext(extrato_filename or extrato_path)[1].lower()
    if ext == ".pdf":
        raw_ext = _extract_extrato_from_pdf(extrato_path)
    else:
        raw_ext = []
        for _sname, srows in _read_all_sheets(extrato_path).items():
            raw_ext.extend(_extract_extrato_rows(srows))

    ext_by_date: Dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    rel_by_date: Dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    extrato_items: List[Dict[str, Any]] = []

    for e in raw_ext:
        dt = str(e.get("date") or "")
        if not dt:
            continue
        amt = Decimal(str(round(float(e.get("amount", 0.0)), 2)))
        ext_by_date[dt] += amt
        dt_br = str(e.get("date_br") or f"{dt[8:10]}/{dt[5:7]}/{dt[0:4]}")
        extrato_items.append(
            {
                "date": dt,
                "date_br": dt_br,
                "history": str(e.get("history") or "").strip(),
                "amount": float(amt),
            }
        )

    for r in relatorio_rows:
        dt = r["date"]
        rel_by_date[dt] += Decimal(str(round(float(r["amount"]), 2)))

    all_dates = sorted(set(ext_by_date.keys()) | set(rel_by_date.keys()))
    conferencia: List[Dict[str, Any]] = []
    ok_days = 0
    div_days = 0

    for dt in all_dates:
        v_ext = float(ext_by_date[dt])
        v_rel = float(rel_by_date[dt])
        diff = round(v_ext - v_rel, 2)
        status = "OK" if abs(diff) <= 0.01 else "DIVERGENTE"
        if status == "OK":
            ok_days += 1
        else:
            div_days += 1
        dt_br = f"{dt[8:10]}/{dt[5:7]}/{dt[0:4]}" if len(dt) == 10 else dt
        conferencia.append(
            {
                "date": dt,
                "date_br": dt_br,
                "valor_extrato": round(v_ext, 2),
                "valor_relatorio": round(v_rel, 2),
                "diferenca": diff,
                "status": status,
            }
        )

    conf_summary = {
        "has_extrato": True,
        "extrato_filename": extrato_filename,
        "extrato_rows_count": len(extrato_items),
        "days_total": len(all_dates),
        "days_ok": ok_days,
        "days_divergent": div_days,
        "total_extrato": round(float(sum(ext_by_date.values(), Decimal("0.00"))), 2),
        "total_relatorio": round(float(sum(rel_by_date.values(), Decimal("0.00"))), 2),
        "total_diferenca": round(
            float(sum(ext_by_date.values(), Decimal("0.00")) - sum(rel_by_date.values(), Decimal("0.00"))),
            2,
        ),
    }
    return conferencia, extrato_items, conf_summary


def process_maria_do_bolo(
    pdf_path: str,
    pdf_filename: str,
    extrato_path: Optional[str] = None,
    extrato_filename: Optional[str] = None,
) -> Dict[str, Any]:
    """Main entry point: converts Maria do Bolo PDF and optionally reconciles against bank statement."""
    parsed = parse_maria_do_bolo_pdf(pdf_path)
    result: Dict[str, Any] = {
        "pdf_filename": pdf_filename,
        **parsed,
        "has_extrato": False,
        "conferencia": [],
        "extrato_items": [],
        "conferencia_summary": None,
    }
    if extrato_path:
        conf, ext_items, conf_sum = _reconcile_daily_with_extrato(
            parsed["rows"], extrato_path, extrato_filename or os.path.basename(extrato_path)
        )
        result["has_extrato"] = True
        result["conferencia"] = conf
        result["extrato_items"] = ext_items
        result["conferencia_summary"] = conf_sum
    return result


def export_maria_do_bolo_to_excel(result: Dict[str, Any], out_path: str) -> str:
    """Exports Maria do Bolo converted data (+ optional Conferência & Itens Divergentes) to Excel."""
    wb = openpyxl.Workbook()

    navy_fill = PatternFill("solid", fgColor="1E3A5F")
    sub_fill = PatternFill("solid", fgColor="F1F5F9")
    total_fill = PatternFill("solid", fgColor="E2E8F0")
    ok_fill = PatternFill("solid", fgColor="ECFDF5")
    div_fill = PatternFill("solid", fgColor="FEF2F2")

    title_font = Font(name="Calibri", size=12, bold=True, color="FFFFFF")
    hdr_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    bold_font = Font(name="Calibri", size=10, bold=True, color="0F172A")
    reg_font = Font(name="Calibri", size=10, color="1E293B")
    green_font = Font(name="Calibri", size=10, bold=True, color="065F46")
    red_font = Font(name="Calibri", size=10, bold=True, color="991B1B")
    thin_side = Side(style="thin", color="CBD5E1")
    border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)
    money_fmt = '#,##0.00;-#,##0.00;"-"'

    # ==================== Sheet 1: Maria do Bolo (DATA | HISTÓRICO | VALOR | SALDO [+ CONTA DÉB / CRÉD]) ====================
    ws = wb.active
    ws.title = "Maria do Bolo"

    mapping_rules: List[Dict[str, Any]] = result.get("mapping_rules") or []
    has_rules = len(mapping_rules) > 0

    def _match_rule(hist_text: str) -> Tuple[str, str]:
        hl = str(hist_text or "").lower()
        for rule in mapping_rules:
            kw = str(rule.get("keyword") or "").strip().lower()
            if kw and kw in hl:
                return (str(rule.get("debit_account") or "").strip(), str(rule.get("credit_account") or "").strip())
        return ("", "")

    ws.merge_cells("A1:F1" if has_rules else "A1:D1")
    ws["A1"] = f"MARIA DO BOLO — {result.get('conta') or result.get('loja', '')} ({result.get('periodo', '')})"
    ws["A1"].font = title_font
    ws["A1"].fill = navy_fill
    ws["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[1].height = 26

    headers = ["DATA", "HISTÓRICO", "VALOR", "SALDO"] + (["CONTA DÉBITO", "CONTA CRÉDITO"] if has_rules else [])
    ws.row_dimensions[2].height = 22
    for col_i, h in enumerate(headers, 1):
        c = ws.cell(row=2, column=col_i, value=h)
        c.font = hdr_font
        c.fill = navy_fill
        c.border = border
        c.alignment = Alignment(
            horizontal="center" if col_i in (1, 5, 6) else ("right" if col_i in (3, 4) else "left"),
            vertical="center",
        )

    r_idx = 3
    if result.get("saldo_inicial") is not None:
        ws.cell(row=r_idx, column=1, value="").border = border
        c_si = ws.cell(row=r_idx, column=2, value="SALDO INICIAL")
        c_si.font = bold_font
        c_si.fill = sub_fill
        c_si.border = border
        c_v = ws.cell(row=r_idx, column=3, value=None)
        c_v.fill = sub_fill
        c_v.border = border
        c_s = ws.cell(row=r_idx, column=4, value=float(result["saldo_inicial"]))
        c_s.font = bold_font
        c_s.fill = sub_fill
        c_s.border = border
        c_s.number_format = money_fmt
        c_s.alignment = Alignment(horizontal="right")
        if has_rules:
            for ci in (5, 6):
                cx = ws.cell(row=r_idx, column=ci, value="")
                cx.fill = sub_fill
                cx.border = border
        r_idx += 1

    rows = result.get("rows") or []
    for item in rows:
        amt = float(item.get("amount", 0.0))
        saldo = item.get("saldo")
        hist_str = item.get("history", "")
        c1 = ws.cell(row=r_idx, column=1, value=item.get("date_br") or item.get("date"))
        c1.font = reg_font
        c1.alignment = Alignment(horizontal="center")
        c1.border = border

        c2 = ws.cell(row=r_idx, column=2, value=hist_str)
        c2.font = reg_font
        c2.border = border

        c3 = ws.cell(row=r_idx, column=3, value=amt)
        c3.font = green_font if amt >= 0 else red_font
        c3.number_format = money_fmt
        c3.alignment = Alignment(horizontal="right")
        c3.border = border

        c4 = ws.cell(row=r_idx, column=4, value=float(saldo) if saldo is not None else None)
        c4.font = reg_font
        c4.number_format = money_fmt
        c4.alignment = Alignment(horizontal="right")
        c4.border = border

        if has_rules:
            d_acc, c_acc = _match_rule(hist_str)
            for ci, val_acc in ((5, d_acc), (6, c_acc)):
                ca = ws.cell(row=r_idx, column=ci, value=val_acc)
                ca.font = reg_font
                ca.alignment = Alignment(horizontal="center")
                ca.border = border
        r_idx += 1

    # Totals row
    summ = result.get("summary") or {}
    ws.cell(row=r_idx, column=1, value="TOTAL").font = bold_font
    ws.cell(row=r_idx, column=1).fill = total_fill
    ws.cell(row=r_idx, column=1).alignment = Alignment(horizontal="center")
    ws.cell(row=r_idx, column=1).border = border

    c_tot_h = ws.cell(
        row=r_idx,
        column=2,
        value=f"{summ.get('total_rows', len(rows))} lançamentos (Recebimentos: {summ.get('count_recebimentos', 0)} | Pagamentos: {summ.get('count_pagamentos', 0)})",
    )
    c_tot_h.font = bold_font
    c_tot_h.fill = total_fill
    c_tot_h.border = border

    c_tot_v = ws.cell(row=r_idx, column=3, value=float(summ.get("resultado_liquido", 0.0)))
    c_tot_v.font = bold_font
    c_tot_v.fill = total_fill
    c_tot_v.number_format = money_fmt
    c_tot_v.alignment = Alignment(horizontal="right")
    c_tot_v.border = border

    c_tot_s = ws.cell(row=r_idx, column=4, value=float(summ["saldo_final"]) if summ.get("saldo_final") is not None else None)
    c_tot_s.font = bold_font
    c_tot_s.fill = total_fill
    c_tot_s.number_format = money_fmt
    c_tot_s.alignment = Alignment(horizontal="right")
    c_tot_s.border = border
    if has_rules:
        for ci in (5, 6):
            cx = ws.cell(row=r_idx, column=ci, value="")
            cx.fill = total_fill
            cx.border = border

    col_widths = [14, 72, 18, 18] + ([18, 18] if has_rules else [])
    for col_i, w in enumerate(col_widths, 1):
        ws.column_dimensions[get_column_letter(col_i)].width = w

    # ==================== Sheet 2: Conferência (when extrato attached) ====================
    conferencia = result.get("conferencia") or []
    if conferencia:
        ws_c = wb.create_sheet(title="Conferência")
        ws_c.merge_cells("A1:E1")
        ws_c["A1"] = "CONFERÊNCIA DIÁRIA — EXTRATO BANCÁRIO × MARIA DO BOLO"
        ws_c["A1"].font = title_font
        ws_c["A1"].fill = navy_fill
        ws_c["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
        ws_c.row_dimensions[1].height = 24

        c_headers = ["Data", "Valor Extrato (R$)", "Valor Maria do Bolo (R$)", "Diferença (R$)", "Status"]
        for col_i, h in enumerate(c_headers, 1):
            c = ws_c.cell(row=2, column=col_i, value=h)
            c.font = hdr_font
            c.fill = navy_fill
            c.border = border
            c.alignment = Alignment(horizontal="center" if col_i in (1, 5) else "right")

        cr = 3
        divergent_dates: List[str] = []
        for row in conferencia:
            is_ok = row.get("status") == "OK"
            if not is_ok:
                divergent_dates.append(row["date"])
            r_fill = ok_fill if is_ok else div_fill
            vals = [row["date_br"], row["valor_extrato"], row["valor_relatorio"], row["diferenca"], row["status"]]
            for col_i, v in enumerate(vals, 1):
                c = ws_c.cell(row=cr, column=col_i, value=v)
                c.fill = r_fill
                c.border = border
                c.font = (green_font if is_ok else red_font) if col_i == 5 else reg_font
                if col_i in (1, 5):
                    c.alignment = Alignment(horizontal="center")
                else:
                    c.number_format = money_fmt
                    c.alignment = Alignment(horizontal="right")
            cr += 1

        for col_i, w in enumerate([14, 22, 24, 18, 16], 1):
            ws_c.column_dimensions[get_column_letter(col_i)].width = w

        # ==================== Sheet 3: Itens Divergentes ====================
        extrato_items = result.get("extrato_items") or []
        if divergent_dates and extrato_items:
            ws_d = wb.create_sheet(title="Itens Divergentes")
            ws_d.merge_cells("A1:D1")
            ws_d["A1"] = "ITENS SEM PAR NOS DIAS DIVERGENTES"
            ws_d["A1"].font = title_font
            ws_d["A1"].fill = PatternFill("solid", fgColor="991B1B")
            ws_d["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
            ws_d.row_dimensions[1].height = 24

            for col_i, h in enumerate(["Data", "Origem", "Histórico", "Valor (R$)"], 1):
                c = ws_d.cell(row=2, column=col_i, value=h)
                c.font = hdr_font
                c.fill = navy_fill
                c.border = border
                c.alignment = Alignment(horizontal="center" if col_i in (1, 2) else ("right" if col_i == 4 else "left"))

            dr = 3
            for dt in divergent_dates:
                ext_day = [e for e in extrato_items if e["date"] == dt]
                rel_day = [r for r in rows if r["date"] == dt]
                pool: Dict[int, List[int]] = defaultdict(list)
                for idx_r, r in enumerate(rel_day):
                    pool[int(round(float(r["amount"]) * 100))].append(idx_r)
                matched_r: set = set()
                for e in ext_day:
                    ck = int(round(float(e["amount"]) * 100))
                    if pool.get(ck):
                        matched_r.add(pool[ck].pop(0))
                    else:
                        for col_i, v in enumerate([e["date_br"], "Só no Extrato", e["history"], float(e["amount"])], 1):
                            c = ws_d.cell(row=dr, column=col_i, value=v)
                            c.fill = div_fill
                            c.border = border
                            c.font = red_font if col_i == 2 else reg_font
                            if col_i in (1, 2):
                                c.alignment = Alignment(horizontal="center")
                            elif col_i == 4:
                                c.number_format = money_fmt
                                c.alignment = Alignment(horizontal="right")
                        dr += 1
                for idx_r, r in enumerate(rel_day):
                    if idx_r not in matched_r:
                        for col_i, v in enumerate([r["date_br"], "Só no Maria do Bolo", r["history"], float(r["amount"])], 1):
                            c = ws_d.cell(row=dr, column=col_i, value=v)
                            c.fill = div_fill
                            c.border = border
                            c.font = red_font if col_i == 2 else reg_font
                            if col_i in (1, 2):
                                c.alignment = Alignment(horizontal="center")
                            elif col_i == 4:
                                c.number_format = money_fmt
                                c.alignment = Alignment(horizontal="right")
                        dr += 1

            for col_i, w in enumerate([14, 22, 64, 18], 1):
                ws_d.column_dimensions[get_column_letter(col_i)].width = w

    wb.save(out_path)
    return out_path
