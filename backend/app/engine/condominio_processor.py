"""
Condomínio — Conciliação de Extratos Individuais por Condomínio contra Relatório Consolidado.

Fluxo:
1. Recebe 1 Relatório Consolidado (.xls, .xlsx, .xlsm, .csv — inclusive HTML-em-.xls),
   processado com a mesma lógica de Associações (PAGAMENTO negativo / RECEBIMENTO positivo).
2. Recebe N extratos bancários individuais (1 por condomínio: .pdf, .xlsx, .xls, .csv),
   reutilizando os extratores universais do sistema (Itaú Mensal multi-conta, Santander,
   BB, Bradesco e OCR automático para PDFs escaneados/vetorizados).
3. Para cada condomínio, procura cada movimentação do extrato no relatório consolidado:
   - 1º: Vínculo exato 1:1 (mesma data + mesmo valor, priorizando histórico com nome do condomínio).
   - 2º: Vínculo agrupado por Boleto (soma exata das linhas de um mesmo Boleto no consolidado
         dentro de ±7 dias, ex.: Sispag CONDOMINIO AMERI = soma do Boleto daquele condomínio).
   - 3º: Vínculo 1:1 por valor exato com tolerância de data (±5 dias).
   - Demais lançamentos: apontados explicitamente como NÃO ENCONTRADOS no consolidado
     (com observação auxiliar se houver um Boleto próximo daquele condomínio com diferença).
4. Exporta planilha Excel formatada com aba Resumo, 1 aba por Condomínio (separando
   Encontrados e Não Encontrados) e aba consolidada "Não Encontrados (Todos)".
"""

from __future__ import annotations

import os
import re
import unicodedata
from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, List, Optional, Set, Tuple

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.engine.associacoes_processor import process_associacoes_files
from app.engine.elyon_processor import (
    _extract_extrato_from_pdf,
    _extract_extrato_rows,
    _read_all_sheets,
)


_BOLETO_RE = re.compile(r"boleto:\s*(\d+)", re.IGNORECASE)


def _norm_text(s: str) -> str:
    """Lowercase ASCII-folded text for fuzzy condominium/history comparison."""
    s = unicodedata.normalize("NFKD", str(s or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", s).strip().lower()


def _parse_iso_date(d: str) -> Optional[datetime]:
    try:
        return datetime.strptime(str(d)[:10], "%Y-%m-%d")
    except Exception:
        return None


def infer_condo_name_from_filename(filename: str) -> str:
    """Derives a clean, readable condominium name from a statement filename.

    Examples:
        '09_2026 extratos cc e invest. philadelphia 1.pdf' -> 'Philadelphia'
        '09_2026 extratos cc e invest. atlanta.pdf'        -> 'Atlanta'
        'extrato_miami_set2026.xlsx'                       -> 'Miami'
    """
    base = os.path.splitext(os.path.basename(filename or ""))[0]
    cleaned = re.sub(r"[_\-\.]+", " ", base)
    # Strip common date/month patterns and generic bank-statement noise words
    cleaned = re.sub(r"\b\d{1,2}\s+\d{4}\b", " ", cleaned)
    cleaned = re.sub(r"\b\d{4}\b", " ", cleaned)
    noise = (
        r"\b(extratos?|cc|c\s*c|conta|corrente|investimentos?|invest|mensal|bancario|"
        r"itau|bradesco|santander|bb|banco|do|brasil|condominio|cond|e|de|da|das|dos|"
        r"jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez|"
        r"janeiro|fevereiro|marco|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)\b"
    )
    cleaned = re.sub(noise, " ", cleaned, flags=re.IGNORECASE)
    # Remove trailing standalone numbers like "1", "2"
    cleaned = re.sub(r"\b\d+\b", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        cleaned = re.sub(r"[_\-]+", " ", base).strip() or "Condomínio"
    return cleaned.title()


def _extract_statement_transactions(file_path: str, filename: str) -> List[Dict[str, Any]]:
    """Extracts bank statement transactions from PDF, Excel, or CSV."""
    ext = os.path.splitext(filename or file_path)[1].lower()
    if ext == ".pdf":
        rows = _extract_extrato_from_pdf(file_path)
    else:
        rows = []
        sheets = _read_all_sheets(file_path)
        for _sheet_name, sheet_rows in sheets.items():
            rows.extend(_extract_extrato_rows(sheet_rows))
    out: List[Dict[str, Any]] = []
    for r in rows:
        amt = round(float(r.get("amount", 0.0)), 2)
        if abs(amt) < 0.005:
            continue
        date_iso = str(r.get("date") or "")
        date_br = str(r.get("date_br") or "")
        if not date_br and len(date_iso) == 10:
            date_br = f"{date_iso[8:10]}/{date_iso[5:7]}/{date_iso[0:4]}"
        out.append(
            {
                "date": date_iso,
                "date_br": date_br,
                "history": str(r.get("history") or "").strip(),
                "amount": amt,
            }
        )
    return out


def _condo_tokens(condo_name: str) -> List[str]:
    norm = _norm_text(condo_name)
    tokens = [t for t in re.split(r"[^a-z0-9]+", norm) if len(t) >= 3]
    stop = {"condominio", "cond", "bloco", "torre", "edificio", "residencial", "parque", "park"}
    return [t for t in tokens if t not in stop] or tokens


def _history_score(cons_history: str, ext_history: str, condo_tokens: List[str]) -> int:
    """Scores how well a consolidated row matches a condominium + bank statement history."""
    c_norm = _norm_text(cons_history)
    e_norm = _norm_text(ext_history)
    score = 0
    for tok in condo_tokens:
        if tok in c_norm:
            score += 50
    # Shared meaningful words between bank statement history and consolidated history
    e_words = {
        w
        for w in re.split(r"[^a-z0-9]+", e_norm)
        if len(w) >= 4
        and w not in {"boleto", "pago", "sispag", "transf", "mesma", "pix", "ted", "doc", "condominio"}
    }
    for w in e_words:
        if w in c_norm:
            score += 15
    return score


def process_condominio_reconciliation(
    consolidated_path: str,
    consolidated_filename: str,
    condo_extrato_specs: List[Tuple[str, str, Optional[str]]],
) -> Dict[str, Any]:
    """Cross-references multiple condominium bank statements against one consolidated report.

    Args:
        consolidated_path: Path to the consolidated report (.xls/.xlsx/.xlsm/.csv).
        consolidated_filename: Original filename of the consolidated report.
        condo_extrato_specs: List of (file_path, original_filename, optional_condo_name).

    Returns:
        Structured dictionary with global summary and per-condominium found / not-found items.
    """
    if not condo_extrato_specs:
        raise ValueError("Envie ao menos um extrato bancário de condomínio.")

    # 1. Parse consolidated report using Associações engine (handles HTML-in-.xls too)
    assoc = process_associacoes_files([(consolidated_path, consolidated_filename)])
    cons_rows: List[Dict[str, Any]] = assoc.get("transformado") or []
    if not cons_rows:
        raise ValueError(
            "Não foi possível extrair lançamentos do relatório consolidado. "
            "Verifique se o arquivo possui colunas de Histórico, Data, Débito e Crédito."
        )

    # Pre-parse dates and Boleto groups in consolidated report
    cons_dates: List[Optional[datetime]] = [_parse_iso_date(r["date"]) for r in cons_rows]
    cons_amounts: List[float] = [round(float(r["amount"]), 2) for r in cons_rows]

    # Group by (boleto_num, date)
    boleto_groups: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for idx, r in enumerate(cons_rows):
        m = _BOLETO_RE.search(r.get("history") or "")
        if not m:
            continue
        bnum = m.group(1)
        key = (bnum, r["date"])
        if key not in boleto_groups:
            boleto_groups[key] = {
                "boleto": bnum,
                "date": r["date"],
                "date_br": r["date_br"],
                "dt": cons_dates[idx],
                "indices": [],
                "sum": 0.0,
                "sample_history": r["history"],
                "norm_text": "",
            }
        g = boleto_groups[key]
        g["indices"].append(idx)
        g["sum"] = round(g["sum"] + cons_amounts[idx], 2)
    for g in boleto_groups.values():
        g["norm_text"] = _norm_text(" ".join(cons_rows[i]["history"] for i in g["indices"][:3]))

    claimed_indices: Set[int] = set()
    condominios_out: List[Dict[str, Any]] = []

    used_names: Dict[str, int] = defaultdict(int)

    for file_path, orig_filename, custom_name in condo_extrato_specs:
        raw_name = (custom_name or "").strip() or infer_condo_name_from_filename(orig_filename)
        used_names[raw_name.lower()] += 1
        condo_name = (
            raw_name
            if used_names[raw_name.lower()] == 1
            else f"{raw_name} ({used_names[raw_name.lower()]})"
        )
        tokens = _condo_tokens(condo_name)

        txs = _extract_statement_transactions(file_path, orig_filename)
        encontrados: List[Dict[str, Any]] = []
        nao_encontrados: List[Dict[str, Any]] = []

        for tx in txs:
            tx_dt = _parse_iso_date(tx["date"])
            tx_amt = tx["amount"]
            tx_hist = tx["history"]

            # --- Tier 1: Exact 1:1 (Same Date + Same Amount) ---
            tier1_cands = [
                idx
                for idx, r in enumerate(cons_rows)
                if idx not in claimed_indices
                and r["date"] == tx["date"]
                and abs(cons_amounts[idx] - tx_amt) <= 0.015
            ]
            if tier1_cands:
                best_idx = max(
                    tier1_cands,
                    key=lambda i: _history_score(cons_rows[i]["history"], tx_hist, tokens),
                )
                claimed_indices.add(best_idx)
                cr = cons_rows[best_idx]
                encontrados.append(
                    {
                        "date": tx["date"],
                        "date_br": tx["date_br"],
                        "extrato_history": tx_hist,
                        "amount": tx_amt,
                        "match_type": "Exato (Data e Valor)",
                        "consolidated_date": cr["date"],
                        "consolidated_date_br": cr["date_br"],
                        "consolidated_history": cr["history"],
                        "consolidated_items_count": 1,
                    }
                )
                continue

            # --- Tier 2: Grouped Boleto Match (Exact Sum within ±7 calendar days) ---
            tier2_cands: List[Tuple[int, int, Dict[str, Any]]] = []
            if tx_dt is not None:
                for g in boleto_groups.values():
                    if g["dt"] is None:
                        continue
                    if abs(g["sum"] - tx_amt) > 0.015:
                        continue
                    day_diff = abs((tx_dt - g["dt"]).days)
                    if day_diff > 7:
                        continue
                    if any(i in claimed_indices for i in g["indices"]):
                        continue
                    kw_score = sum(50 for tok in tokens if tok in g["norm_text"])
                    tier2_cands.append((kw_score, -day_diff, g))

            if tier2_cands:
                tier2_cands.sort(key=lambda x: (x[0], x[1]), reverse=True)
                best_g = tier2_cands[0][2]
                for i in best_g["indices"]:
                    claimed_indices.add(i)
                encontrados.append(
                    {
                        "date": tx["date"],
                        "date_br": tx["date_br"],
                        "extrato_history": tx_hist,
                        "amount": tx_amt,
                        "match_type": f"Agrupado (Boleto {best_g['boleto']} • {len(best_g['indices'])} itens)",
                        "consolidated_date": best_g["date"],
                        "consolidated_date_br": best_g["date_br"],
                        "consolidated_history": best_g["sample_history"],
                        "consolidated_items_count": len(best_g["indices"]),
                    }
                )
                continue

            # --- Tier 3: 1:1 Exact Amount with Date Tolerance (±5 calendar days) ---
            tier3_cands: List[Tuple[int, int, int]] = []
            if tx_dt is not None:
                for idx, r in enumerate(cons_rows):
                    if idx in claimed_indices:
                        continue
                    if abs(cons_amounts[idx] - tx_amt) > 0.015:
                        continue
                    c_dt = cons_dates[idx]
                    if c_dt is None:
                        continue
                    day_diff = abs((tx_dt - c_dt).days)
                    if day_diff > 5:
                        continue
                    sc = _history_score(r["history"], tx_hist, tokens)
                    tier3_cands.append((sc, -day_diff, idx))

            if tier3_cands:
                tier3_cands.sort(key=lambda x: (x[0], x[1]), reverse=True)
                best_idx = tier3_cands[0][2]
                claimed_indices.add(best_idx)
                cr = cons_rows[best_idx]
                encontrados.append(
                    {
                        "date": tx["date"],
                        "date_br": tx["date_br"],
                        "extrato_history": tx_hist,
                        "amount": tx_amt,
                        "match_type": "Valor Exato (Diferença de Data)",
                        "consolidated_date": cr["date"],
                        "consolidated_date_br": cr["date_br"],
                        "consolidated_history": cr["history"],
                        "consolidated_items_count": 1,
                    }
                )
                continue

            # --- Not Found in Consolidated ---
            observation = ""
            # Helpful non-binding hint if there's an unclaimed Boleto for this condo within ±7 days
            # and within 25% of the statement amount (avoids noisy hints on tiny yields like R$ 0,72)
            if tx_dt is not None and tokens and tx_amt >= 100.0:
                near_boletos: List[Tuple[float, Dict[str, Any]]] = []
                for g in boleto_groups.values():
                    if g["dt"] is None:
                        continue
                    if abs((tx_dt - g["dt"]).days) > 7:
                        continue
                    if any(i in claimed_indices for i in g["indices"]):
                        continue
                    if any(tok in g["norm_text"] for tok in tokens):
                        diff = round(tx_amt - g["sum"], 2)
                        if g["sum"] > 0 and (abs(diff) / g["sum"]) <= 0.25:
                            near_boletos.append((abs(diff), g))
                if near_boletos:
                    near_boletos.sort(key=lambda x: x[0])
                    ng = near_boletos[0][1]
                    diff_val = round(tx_amt - ng["sum"], 2)
                    b_sum_fmt = f"{ng['sum']:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                    diff_fmt = f"{abs(diff_val):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                    observation = (
                        f"Boleto {ng['boleto']} ({ng['date_br']}, {len(ng['indices'])} itens) "
                        f"soma R$ {b_sum_fmt} (diferença de R$ {diff_fmt})"
                    )

            nao_encontrados.append(
                {
                    "date": tx["date"],
                    "date_br": tx["date_br"],
                    "extrato_history": tx_hist,
                    "amount": tx_amt,
                    "reason": "Não encontrado no relatório consolidado",
                    "observation": observation,
                }
            )

        total_ext = len(txs)
        enc_cnt = len(encontrados)
        nenc_cnt = len(nao_encontrados)
        val_total = round(sum(t["amount"] for t in txs), 2)
        val_enc = round(sum(e["amount"] for e in encontrados), 2)
        val_nenc = round(sum(n["amount"] for n in nao_encontrados), 2)
        pct = round((enc_cnt / total_ext) * 100, 1) if total_ext > 0 else 0.0

        condominios_out.append(
            {
                "name": condo_name,
                "filename": orig_filename,
                "summary": {
                    "total_extrato": total_ext,
                    "encontrados_count": enc_cnt,
                    "nao_encontrados_count": nenc_cnt,
                    "valor_total_extrato": val_total,
                    "valor_encontrados": val_enc,
                    "valor_nao_encontrados": val_nenc,
                    "pct_encontrados": pct,
                },
                "encontrados": encontrados,
                "nao_encontrados": nao_encontrados,
            }
        )

    tot_ext_all = sum(c["summary"]["total_extrato"] for c in condominios_out)
    tot_enc_all = sum(c["summary"]["encontrados_count"] for c in condominios_out)
    tot_nenc_all = sum(c["summary"]["nao_encontrados_count"] for c in condominios_out)
    val_enc_all = round(sum(c["summary"]["valor_encontrados"] for c in condominios_out), 2)
    val_nenc_all = round(sum(c["summary"]["valor_nao_encontrados"] for c in condominios_out), 2)
    pct_all = round((tot_enc_all / tot_ext_all) * 100, 1) if tot_ext_all > 0 else 0.0

    return {
        "consolidated_filename": consolidated_filename,
        "consolidated_total_rows": len(cons_rows),
        "summary": {
            "total_condominios": len(condominios_out),
            "total_extrato_rows": tot_ext_all,
            "total_encontrados": tot_enc_all,
            "total_nao_encontrados": tot_nenc_all,
            "valor_encontrados": val_enc_all,
            "valor_nao_encontrados": val_nenc_all,
            "pct_encontrados": pct_all,
        },
        "condominios": condominios_out,
    }


def _safe_sheet_name(name: str, used: Set[str]) -> str:
    """Sanitizes Excel sheet title (max 31 chars, no []:*?/\\, unique)."""
    clean = re.sub(r"[\[\]:\*\?/\\]+", " ", str(name or "Condominio")).strip()
    clean = re.sub(r"\s+", " ", clean) or "Condominio"
    base = clean[:31]
    candidate = base
    n = 2
    while candidate.lower() in used:
        suffix = f" ({n})"
        candidate = f"{base[: 31 - len(suffix)]}{suffix}"
        n += 1
    used.add(candidate.lower())
    return candidate


def export_condominio_to_excel(result: Dict[str, Any], out_path: str) -> str:
    """Exports the Condominium reconciliation result to a multi-sheet Excel workbook.

    Sheets:
      1. Resumo
      2..N+1. One sheet per Condominium (Encontrados + Não Encontrados separated)
      N+2. Não Encontrados (Todos)
    """
    wb = openpyxl.Workbook()
    used_sheets: Set[str] = set()

    # Palette & styles
    navy_fill = PatternFill("solid", fgColor="1E3A5F")
    green_hdr_fill = PatternFill("solid", fgColor="0F766E")
    red_hdr_fill = PatternFill("solid", fgColor="991B1B")
    sub_fill = PatternFill("solid", fgColor="F1F5F9")
    green_row_fill = PatternFill("solid", fgColor="ECFDF5")
    red_row_fill = PatternFill("solid", fgColor="FEF2F2")
    total_fill = PatternFill("solid", fgColor="E2E8F0")

    title_font = Font(name="Calibri", size=13, bold=True, color="FFFFFF")
    hdr_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    sec_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    bold_font = Font(name="Calibri", size=10, bold=True, color="0F172A")
    reg_font = Font(name="Calibri", size=10, color="1E293B")
    green_font = Font(name="Calibri", size=10, bold=True, color="065F46")
    red_font = Font(name="Calibri", size=10, bold=True, color="991B1B")
    thin_side = Side(style="thin", color="CBD5E1")
    border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    money_fmt = '#,##0.00;-#,##0.00;"-"'
    pct_fmt = "0.0%"

    # ==================== Sheet 1: Resumo ====================
    ws_res = wb.active
    ws_res.title = _safe_sheet_name("Resumo", used_sheets)
    ws_res.views.sheetView[0].showGridLines = True

    ws_res.merge_cells("A1:H1")
    ws_res["A1"] = f"CONCILIAÇÃO DE CONDOMÍNIOS — Consolidado: {result.get('consolidated_filename', '')}"
    ws_res["A1"].font = title_font
    ws_res["A1"].fill = navy_fill
    ws_res["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws_res.row_dimensions[1].height = 28

    ws_res.merge_cells("A2:H2")
    ws_res["A2"] = (
        f"Total de lançamentos no relatório consolidado: {result.get('consolidated_total_rows', 0)} | "
        f"Condomínios analisados: {result['summary']['total_condominios']}"
    )
    ws_res["A2"].font = bold_font
    ws_res["A2"].fill = sub_fill
    ws_res["A2"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws_res.row_dimensions[2].height = 20

    res_headers = [
        "Condomínio",
        "Arquivo do Extrato",
        "Lanç. Extrato",
        "Encontrados",
        "Não Encontrados",
        "% Encontrado",
        "Valor Encontrado (R$)",
        "Valor Não Encontrado (R$)",
    ]
    ws_res.row_dimensions[4].height = 22
    for col_i, h in enumerate(res_headers, 1):
        c = ws_res.cell(row=4, column=col_i, value=h)
        c.font = hdr_font
        c.fill = navy_fill
        c.alignment = Alignment(horizontal="center" if col_i >= 3 else "left", vertical="center")
        c.border = border

    r_idx = 5
    for condo in result.get("condominios", []):
        s = condo["summary"]
        vals = [
            condo["name"],
            condo["filename"],
            s["total_extrato"],
            s["encontrados_count"],
            s["nao_encontrados_count"],
            (s["pct_encontrados"] / 100.0),
            s["valor_encontrados"],
            s["valor_nao_encontrados"],
        ]
        for col_i, v in enumerate(vals, 1):
            c = ws_res.cell(row=r_idx, column=col_i, value=v)
            c.font = bold_font if col_i == 1 else reg_font
            c.border = border
            if col_i == 4:
                c.font = green_font
                c.alignment = Alignment(horizontal="center")
            elif col_i == 5:
                c.font = red_font if s["nao_encontrados_count"] > 0 else green_font
                c.alignment = Alignment(horizontal="center")
            elif col_i == 3:
                c.alignment = Alignment(horizontal="center")
            elif col_i == 6:
                c.number_format = pct_fmt
                c.alignment = Alignment(horizontal="center")
            elif col_i in (7, 8):
                c.number_format = money_fmt
                c.alignment = Alignment(horizontal="right")
        r_idx += 1

    # Totals row
    gs = result["summary"]
    tot_vals = [
        "TOTAL GERAL",
        "",
        gs["total_extrato_rows"],
        gs["total_encontrados"],
        gs["total_nao_encontrados"],
        (gs["pct_encontrados"] / 100.0),
        gs["valor_encontrados"],
        gs["valor_nao_encontrados"],
    ]
    for col_i, v in enumerate(tot_vals, 1):
        c = ws_res.cell(row=r_idx, column=col_i, value=v)
        c.font = bold_font
        c.fill = total_fill
        c.border = border
        if col_i in (3, 4, 5):
            c.alignment = Alignment(horizontal="center")
        elif col_i == 6:
            c.number_format = pct_fmt
            c.alignment = Alignment(horizontal="center")
        elif col_i in (7, 8):
            c.number_format = money_fmt
            c.alignment = Alignment(horizontal="right")

    for col_i, w in enumerate([24, 40, 14, 14, 17, 15, 22, 24], 1):
        ws_res.column_dimensions[get_column_letter(col_i)].width = w

    # ==================== Per-Condominium Sheets ====================
    all_missing: List[Tuple[str, Dict[str, Any]]] = []

    for condo in result.get("condominios", []):
        ws = wb.create_sheet(title=_safe_sheet_name(condo["name"], used_sheets))
        s = condo["summary"]

        ws.merge_cells("A1:G1")
        ws["A1"] = f"CONDOMÍNIO: {condo['name'].upper()} — Extrato: {condo['filename']}"
        ws["A1"].font = title_font
        ws["A1"].fill = navy_fill
        ws["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
        ws.row_dimensions[1].height = 26

        ws.merge_cells("A2:G2")
        ws["A2"] = (
            f"Extrato: {s['total_extrato']} lançamentos | "
            f"Encontrados no Consolidado: {s['encontrados_count']} ({s['pct_encontrados']}%) | "
            f"Não Encontrados: {s['nao_encontrados_count']}"
        )
        ws["A2"].font = bold_font
        ws["A2"].fill = sub_fill
        ws["A2"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
        ws.row_dimensions[2].height = 20

        # Section 1: Encontrados
        row_cur = 4
        ws.merge_cells(start_row=row_cur, start_column=1, end_row=row_cur, end_column=7)
        ws.cell(row=row_cur, column=1, value=f"ENCONTRADOS NO RELATÓRIO CONSOLIDADO ({s['encontrados_count']})").font = sec_font
        ws.cell(row=row_cur, column=1).fill = green_hdr_fill
        ws.cell(row=row_cur, column=1).alignment = Alignment(horizontal="left", vertical="center", indent=1)
        ws.row_dimensions[row_cur].height = 22
        row_cur += 1

        enc_headers = [
            "Data Extrato",
            "Histórico no Extrato",
            "Valor (R$)",
            "Tipo de Vínculo",
            "Data Consolidado",
            "Histórico no Consolidado",
            "Qtd. Itens",
        ]
        for col_i, h in enumerate(enc_headers, 1):
            c = ws.cell(row=row_cur, column=col_i, value=h)
            c.font = bold_font
            c.fill = sub_fill
            c.border = border
            c.alignment = Alignment(horizontal="center" if col_i in (1, 3, 5, 7) else "left")
        row_cur += 1

        if condo["encontrados"]:
            for item in condo["encontrados"]:
                vals = [
                    item["date_br"],
                    item["extrato_history"],
                    item["amount"],
                    item["match_type"],
                    item["consolidated_date_br"],
                    item["consolidated_history"],
                    item["consolidated_items_count"],
                ]
                for col_i, v in enumerate(vals, 1):
                    c = ws.cell(row=row_cur, column=col_i, value=v)
                    c.font = reg_font
                    c.fill = green_row_fill
                    c.border = border
                    if col_i in (1, 5, 7):
                        c.alignment = Alignment(horizontal="center")
                    elif col_i == 3:
                        c.number_format = money_fmt
                        c.alignment = Alignment(horizontal="right")
                row_cur += 1
        else:
            ws.merge_cells(start_row=row_cur, start_column=1, end_row=row_cur, end_column=7)
            c = ws.cell(row=row_cur, column=1, value="Nenhum lançamento encontrado no relatório consolidado.")
            c.font = reg_font
            c.border = border
            row_cur += 1

        # Section 2: Não Encontrados
        row_cur += 1
        ws.merge_cells(start_row=row_cur, start_column=1, end_row=row_cur, end_column=7)
        ws.cell(
            row=row_cur,
            column=1,
            value=f"NÃO ENCONTRADOS NO CONSOLIDADO — CONSTAM APENAS NO EXTRATO ({s['nao_encontrados_count']})",
        ).font = sec_font
        ws.cell(row=row_cur, column=1).fill = red_hdr_fill
        ws.cell(row=row_cur, column=1).alignment = Alignment(horizontal="left", vertical="center", indent=1)
        ws.row_dimensions[row_cur].height = 22
        row_cur += 1

        nenc_headers = [
            "Data Extrato",
            "Histórico no Extrato",
            "Valor (R$)",
            "Status",
            "Observação",
            "",
            "",
        ]
        for col_i in range(1, 8):
            c = ws.cell(row=row_cur, column=col_i, value=nenc_headers[col_i - 1])
            c.font = bold_font
            c.fill = sub_fill
            c.border = border
            c.alignment = Alignment(horizontal="center" if col_i in (1, 3) else "left")
        ws.merge_cells(start_row=row_cur, start_column=5, end_row=row_cur, end_column=7)
        row_cur += 1

        if condo["nao_encontrados"]:
            for item in condo["nao_encontrados"]:
                all_missing.append((condo["name"], item))
                ws.merge_cells(start_row=row_cur, start_column=5, end_row=row_cur, end_column=7)
                vals = [
                    item["date_br"],
                    item["extrato_history"],
                    item["amount"],
                    item["reason"],
                    item.get("observation") or "—",
                ]
                for col_i in range(1, 8):
                    v = vals[col_i - 1] if col_i <= 5 else None
                    c = ws.cell(row=row_cur, column=col_i, value=v)
                    c.font = red_font if col_i == 4 else reg_font
                    c.fill = red_row_fill
                    c.border = border
                    if col_i == 1:
                        c.alignment = Alignment(horizontal="center")
                    elif col_i == 3:
                        c.number_format = money_fmt
                        c.alignment = Alignment(horizontal="right")
                row_cur += 1
        else:
            ws.merge_cells(start_row=row_cur, start_column=1, end_row=row_cur, end_column=7)
            c = ws.cell(row=row_cur, column=1, value="Todos os lançamentos deste extrato foram encontrados no consolidado!")
            c.font = green_font
            c.border = border
            row_cur += 1

        for col_i, w in enumerate([14, 34, 16, 32, 16, 56, 12], 1):
            ws.column_dimensions[get_column_letter(col_i)].width = w

    # ==================== Final Sheet: Não Encontrados (Todos) ====================
    ws_miss = wb.create_sheet(title=_safe_sheet_name("Não Encontrados (Todos)", used_sheets))
    ws_miss.merge_cells("A1:F1")
    ws_miss["A1"] = f"LANÇAMENTOS DO EXTRATO NÃO ENCONTRADOS NO CONSOLIDADO ({len(all_missing)})"
    ws_miss["A1"].font = title_font
    ws_miss["A1"].fill = red_hdr_fill
    ws_miss["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws_miss.row_dimensions[1].height = 26

    miss_headers = ["Condomínio", "Data Extrato", "Histórico no Extrato", "Valor (R$)", "Status", "Observação"]
    ws_miss.row_dimensions[3].height = 22
    for col_i, h in enumerate(miss_headers, 1):
        c = ws_miss.cell(row=3, column=col_i, value=h)
        c.font = hdr_font
        c.fill = navy_fill
        c.border = border
        c.alignment = Alignment(horizontal="center" if col_i in (2, 4) else "left")

    mr = 4
    if all_missing:
        for condo_name, item in all_missing:
            vals = [
                condo_name,
                item["date_br"],
                item["extrato_history"],
                item["amount"],
                item["reason"],
                item.get("observation") or "—",
            ]
            for col_i, v in enumerate(vals, 1):
                c = ws_miss.cell(row=mr, column=col_i, value=v)
                c.font = bold_font if col_i == 1 else (red_font if col_i == 5 else reg_font)
                c.fill = red_row_fill
                c.border = border
                if col_i == 2:
                    c.alignment = Alignment(horizontal="center")
                elif col_i == 4:
                    c.number_format = money_fmt
                    c.alignment = Alignment(horizontal="right")
            mr += 1
    else:
        ws_miss.merge_cells("A4:F4")
        ws_miss["A4"] = "Nenhum lançamento ausente — 100% dos extratos encontrados no consolidado!"
        ws_miss["A4"].font = green_font

    for col_i, w in enumerate([22, 14, 34, 16, 36, 48], 1):
        ws_miss.column_dimensions[get_column_letter(col_i)].width = w

    wb.save(out_path)
    return out_path
