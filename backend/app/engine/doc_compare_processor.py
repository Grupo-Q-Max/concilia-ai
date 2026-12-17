"""
Motor de Comparativo entre Documentos (Conciliador Contábil).

Suporta conciliação cruzada entre dois documentos distintos, iniciando pelo layout:
- `folha_x_razao_salarios`: Relatório de Líquidos da Folha × Razão da Conta Salários
"""

from __future__ import annotations

import csv
import datetime as dt
import re
import unicodedata
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side


def _norm_text(value: Any) -> str:
    raw = str(value or "").strip()
    nfkd = unicodedata.normalize("NFKD", raw)
    no_acc = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", no_acc).strip().upper()


def _name_tokens(name: str) -> List[str]:
    stop = {"DA", "DE", "DO", "DAS", "DOS", "E"}
    tokens = re.findall(r"[A-Z]+", _norm_text(name))
    return [t for t in tokens if len(t) > 1 and t not in stop]


def _parse_money(value: Any) -> Optional[Decimal]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        try:
            d = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            return d
        except Exception:
            return None
    s = str(value).strip()
    if not s:
        return None
    # Remove trailing d/c markers and currency symbols
    s = re.sub(r"[Rr]\$\s*", "", s)
    s = re.sub(r"[dDcC]\s*$", "", s).strip()
    s = s.replace(" ", "")
    if not re.match(r"^-?[\d.,]+$", s):
        return None
    # Detect decimal separator
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        if len(s.split(",")[-1]) <= 2:
            s = s.replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "." in s:
        parts = s.split(".")
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3):
            s = s.replace(".", "")
    try:
        return Decimal(s).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except Exception:
        return None


def _read_tabular_rows(file_path: str) -> List[List[Any]]:
    ext = Path(file_path).suffix.lower()
    if ext == ".csv":
        for enc in ("utf-8-sig", "latin-1", "cp1252"):
            try:
                with open(file_path, "r", encoding=enc, newline="") as fh:
                    sample = fh.read(4096)
                    fh.seek(0)
                    delim = ";" if sample.count(";") >= sample.count(",") else ","
                    return [list(row) for row in csv.reader(fh, delimiter=delim)]
            except UnicodeDecodeError:
                continue
        return []

    if ext == ".xls":
        try:
            import xlrd  # type: ignore

            wb = xlrd.open_workbook(file_path)
            sh = wb.sheet_by_index(0)
            rows: List[List[Any]] = []
            for r_idx in range(sh.nrows):
                row_vals: List[Any] = []
                for c_idx in range(sh.ncols):
                    cell = sh.cell(r_idx, c_idx)
                    val = cell.value
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        try:
                            tup = xlrd.xldate_as_tuple(val, wb.datemode)
                            val = dt.date(tup[0], tup[1], tup[2])
                        except Exception:
                            pass
                    row_vals.append(val)
                rows.append(row_vals)
            return rows
        except Exception:
            pass

    wb_ox = openpyxl.load_workbook(file_path, data_only=True, read_only=True)
    try:
        ws = wb_ox.active
        return [list(row) for row in ws.iter_rows(values_only=True)]
    finally:
        wb_ox.close()


def _parse_competence(val: Any) -> Optional[str]:
    """Parses MM/YY, MM/YYYY, or date into 'MM/YYYY'."""
    if isinstance(val, dt.datetime):
        return f"{val.month:02d}/{val.year}"
    if isinstance(val, dt.date):
        return f"{val.month:02d}/{val.year}"
    s = str(val or "").strip()
    m = re.match(r"^(\d{1,2})/(\d{2,4})$", s)
    if m:
        mm = int(m.group(1))
        yy = int(m.group(2))
        if yy < 100:
            yy += 2000
        if 1 <= mm <= 12 and 2000 <= yy <= 2100:
            return f"{mm:02d}/{yy}"
    return None


def _prev_month(mm_yyyy: str) -> Optional[str]:
    try:
        mm, yy = [int(x) for x in mm_yyyy.split("/")]
        if mm == 1:
            return f"12/{yy - 1}"
        return f"{mm - 1:02d}/{yy}"
    except Exception:
        return None


def _parse_date_cell(val: Any) -> Optional[dt.date]:
    if isinstance(val, dt.datetime):
        return val.date()
    if isinstance(val, dt.date):
        return val
    s = str(val or "").strip()
    if not s:
        return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%y"):
        try:
            return dt.datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return None


def _parse_relatorio_liquidos(rows: List[List[Any]]) -> List[Dict[str, Any]]:
    """
    Extracts employee net salary rows from 'Relatório de Líquidos' (repeating monthly blocks).
    """
    # Reject Razão files early so they are never misparsed as a Folha report
    for row in rows[:20]:
        row_u = [_norm_text(c) for c in row]
        if any("HISTORICO" in t for t in row_u) and any("DEBITO" in t for t in row_u) and any("CREDITO" in t for t in row_u):
            return []

    entries: List[Dict[str, Any]] = []
    current_comp: Optional[str] = None
    name_col: Optional[int] = None
    val_col: Optional[int] = None

    for r_idx, row in enumerate(rows, start=1):
        non_empty = [(i, c) for i, c in enumerate(row) if c is not None and str(c).strip() != ""]
        if not non_empty:
            continue

        # Check competence header row (single date/MM-YY cell)
        if len(non_empty) == 1:
            comp = _parse_competence(non_empty[0][1])
            if comp:
                current_comp = comp
                continue

        # Check column header row ("Nome do empregado" ... "Valor")
        row_upper = [_norm_text(c) for c in row]
        if any("NOME DO EMPREGADO" in txt or "FUNCIONARIO" in txt or "COLABORADOR" in txt for txt in row_upper):
            for i, txt in enumerate(row_upper):
                if "NOME" in txt or "FUNCIONARIO" in txt or "COLABORADOR" in txt:
                    name_col = i
                elif "VALOR" in txt or "LIQUIDO" in txt:
                    val_col = i
            continue

        # Ignore footer/summary/text-in-words rows
        joined = " ".join(row_upper)
        if any(
            kw in joined
            for kw in (
                "EMPREGADOS:",
                "CONTRIBUINTES:",
                "TOTAL DA EMPRESA",
                "TOTAL GERAL",
                "SUBTOTAL",
                "RELATORIO DE LIQUIDOS",
                "EMPRESA:",
            )
        ):
            continue
        if len(non_empty) == 1 and str(non_empty[0][1]).strip().startswith("("):
            continue

        # Extract name and numeric value
        cand_name: Optional[str] = None
        cand_val: Optional[Decimal] = None

        if name_col is not None and name_col < len(row) and row[name_col] is not None:
            txt = str(row[name_col]).strip()
            if txt and re.search(r"[A-Za-zÀ-ÿ]{3,}", txt):
                cand_name = txt

        # Value may be in val_col or val_col-1 (merged header cell quirk in .xls exports!)
        search_cols = []
        if val_col is not None:
            search_cols.extend([val_col, val_col - 1, val_col + 1])
        for i in range(len(row) - 1, -1, -1):
            if i not in search_cols:
                search_cols.append(i)

        for ci in search_cols:
            if 0 <= ci < len(row) and ci != name_col:
                parsed = _parse_money(row[ci])
                if parsed is not None and parsed > Decimal("0.00"):
                    cand_val = parsed
                    break

        if cand_name is None:
            for ci, c in non_empty:
                txt = str(c).strip()
                if re.search(r"[A-Za-zÀ-ÿ]{3,}", txt) and _parse_money(c) is None:
                    cand_name = txt
                    break

        if cand_name and cand_val is not None and cand_val > Decimal("0.00"):
            entries.append({
                "row_index": r_idx,
                "competence": current_comp or "SEM_COMPETENCIA",
                "name": cand_name.strip(),
                "name_norm": _norm_text(cand_name),
                "amount": cand_val,
                "amount_float": float(cand_val),
            })

    return entries


def _extract_employee_from_razao_history(history: str) -> str:
    h = str(history or "").strip()
    # Extract substring after "SALÁRIO:" or "SALÁRIOS:" or "PAGAMENTO ...:"
    m = re.search(r"SAL[AÁ]RIOS?\s*:\s*(.+)$", h, flags=re.IGNORECASE)
    if m:
        name_part = m.group(1).strip()
    elif ":" in h:
        name_part = h.split(":", 1)[1].strip()
    else:
        name_part = h
    # Remove trailing DD/MM or DD/MM/YYYY date
    name_part = re.sub(r"\s+\d{1,2}/\d{1,2}(?:/\d{2,4})?\s*$", "", name_part).strip()
    return name_part


def _parse_razao_salarios(rows: List[List[Any]]) -> List[Dict[str, Any]]:
    """
    Extracts salary payment rows from a Razão Contábil spreadsheet (Data, Histórico, Débito, Crédito).
    """
    header_idx: Optional[int] = None
    date_col = 0
    hist_col = 1
    deb_col = 2
    cred_col = 3

    for i, row in enumerate(rows[:25]):
        upper = [_norm_text(c) for c in row]
        if any("HISTORICO" in u for u in upper) and any("DEBITO" in u or "VALOR" in u for u in upper):
            header_idx = i
            for ci, u in enumerate(upper):
                if "DATA" in u:
                    date_col = ci
                elif "HISTORICO" in u or "DESCRICAO" in u:
                    hist_col = ci
                elif "DEBITO" in u or "VALOR" in u:
                    deb_col = ci
                elif "CREDITO" in u:
                    cred_col = ci
            break

    start_row = (header_idx + 1) if header_idx is not None else 0
    entries: List[Dict[str, Any]] = []

    for r_idx, row in enumerate(rows[start_row:], start=start_row + 1):
        if len(row) <= max(date_col, hist_col, deb_col):
            continue
        hist = str(row[hist_col] or "").strip()
        hist_norm = _norm_text(hist)
        if not hist_norm:
            continue
        if any(kw in hist_norm for kw in ("SALDO EM ABERTO", "SALDO ANTERIOR", "TOTAL", "TRANSPORTE")):
            continue

        d_val = _parse_date_cell(row[date_col])
        deb = _parse_money(row[deb_col])
        if d_val is None or deb is None or deb <= Decimal("0.00"):
            continue

        emp_name = _extract_employee_from_razao_history(hist)
        pay_month = f"{d_val.month:02d}/{d_val.year}"
        entries.append({
            "row_index": r_idx,
            "date": d_val.isoformat(),
            "date_br": d_val.strftime("%d/%m/%Y"),
            "payment_month": pay_month,
            "expected_competence": _prev_month(pay_month) or pay_month,
            "history": hist,
            "name": emp_name,
            "name_norm": _norm_text(emp_name),
            "amount": deb,
            "amount_float": float(deb),
        })

    return entries


def _names_match_score(folha_norm: str, razao_norm: str) -> int:
    """
    Returns match score (0 = no match, 100 = exact/prefix match, 70-95 = strong token match).
    Handles truncated names in Razão (e.g. 'ALEXANDRA GABRIELA PI' vs 'ALEXANDRA GABRIELA PIETRAGALA...')
    and omitted middle names (e.g. 'ANA BEATRIZ SANTANA V' vs 'ANA BEATRIZ MACHADO DIAS SANTANA').
    """
    if not folha_norm or not razao_norm:
        return 0
    if folha_norm == razao_norm:
        return 100
    # Prefix match (Razão truncates at ~21 chars)
    if len(razao_norm) >= 8 and folha_norm.startswith(razao_norm):
        return 98
    if len(folha_norm) >= 8 and razao_norm.startswith(folha_norm):
        return 98

    f_toks = _name_tokens(folha_norm)
    r_toks = _name_tokens(razao_norm)
    if not f_toks or not r_toks:
        return 0

    # First name MUST match (or be a prefix of the other)
    if not (f_toks[0] == r_toks[0] or f_toks[0].startswith(r_toks[0]) or r_toks[0].startswith(f_toks[0])):
        return 0

    matched_tokens = 0
    for rt in r_toks:
        if any(ft == rt or ft.startswith(rt) or rt.startswith(ft) for ft in f_toks):
            matched_tokens += 1

    # Require at least 2 matching tokens (or all tokens if only 2 exist)
    if matched_tokens >= 2 and matched_tokens >= len(r_toks) - 1:
        return 75 + min(20, matched_tokens * 5)
    return 0


def compare_folha_vs_razao_salarios(
    file_a_path: str,
    file_a_name: str,
    file_b_path: str,
    file_b_name: str,
) -> Dict[str, Any]:
    """
    Reconciles Relatório de Líquidos da Folha (Doc A) against Razão da Conta Salários (Doc B).
    Auto-swaps A/B if user uploaded them in reverse order.
    """
    rows_a = _read_tabular_rows(file_a_path)
    rows_b = _read_tabular_rows(file_b_path)

    folha_a = _parse_relatorio_liquidos(rows_a)
    razao_b = _parse_razao_salarios(rows_b)

    doc_a_label = file_a_name
    doc_b_label = file_b_name

    # Auto-detect if user uploaded Razão in slot A and Folha in slot B
    if not folha_a or not razao_b:
        folha_alt = _parse_relatorio_liquidos(rows_b)
        razao_alt = _parse_razao_salarios(rows_a)
        if folha_alt and razao_alt:
            folha_a, razao_b = folha_alt, razao_alt
            doc_a_label, doc_b_label = file_b_name, file_a_name

    if not folha_a:
        raise ValueError(
            "Não foi possível identificar lançamentos no Relatório de Líquidos da Folha. "
            "Verifique se o arquivo contém as colunas 'Nome do empregado' e 'Valor'."
        )
    if not razao_b:
        raise ValueError(
            "Não foi possível identificar pagamentos no Razão da Conta Salários. "
            "Verifique se o arquivo contém as colunas 'Data', 'Histórico' e 'Débito'."
        )

    folha_comps = sorted({e["competence"] for e in folha_a})
    # Determine whether Razão payments map to previous month (typical: 07/2026 paid in 08/2026) or same month
    prev_hits = sum(1 for r in razao_b if r["expected_competence"] in folha_comps)
    same_hits = sum(1 for r in razao_b if r["payment_month"] in folha_comps)
    use_prev_month = prev_hits >= same_hits

    folha_by_comp: Dict[str, List[Dict[str, Any]]] = {}
    for f in folha_a:
        folha_by_comp.setdefault(f["competence"], []).append(f)

    razao_by_comp: Dict[str, List[Dict[str, Any]]] = {}
    for r in razao_b:
        comp_key = r["expected_competence"] if use_prev_month else r["payment_month"]
        razao_by_comp.setdefault(comp_key, []).append(r)

    def _comp_sort_key(c: str) -> Tuple[int, int]:
        try:
            mm, yy = [int(x) for x in c.split("/")]
            return (yy, mm)
        except Exception:
            return (9999, 99)

    all_comps = sorted(set(folha_by_comp.keys()) | set(razao_by_comp.keys()), key=_comp_sort_key)

    comparison_rows: List[Dict[str, Any]] = []
    competence_summaries: List[Dict[str, Any]] = []

    total_folha = Decimal("0.00")
    total_razao = Decimal("0.00")
    total_conciliados = 0
    total_div_valor = 0
    total_so_folha = 0
    total_so_razao = 0

    for comp in all_comps:
        f_list = folha_by_comp.get(comp, [])
        r_list = razao_by_comp.get(comp, [])

        matched_f = set()
        matched_r = set()
        comp_conc = 0
        comp_div = 0
        comp_so_f = 0
        comp_so_r = 0

        # Pass 1: Exact name match + exact cent amount
        for fi, f_item in enumerate(f_list):
            best_ri = None
            best_score = 0
            for ri, r_item in enumerate(r_list):
                if ri in matched_r:
                    continue
                if f_item["amount"] != r_item["amount"]:
                    continue
                sc = _names_match_score(f_item["name_norm"], r_item["name_norm"])
                if sc > best_score:
                    best_score = sc
                    best_ri = ri
            if best_ri is not None and best_score >= 75:
                matched_f.add(fi)
                matched_r.add(best_ri)
                r_item = r_list[best_ri]
                comp_conc += 1
                comparison_rows.append({
                    "competence": comp,
                    "status": "CONCILIADO",
                    "employee_folha": f_item["name"],
                    "employee_razao": r_item["name"],
                    "date_razao": r_item["date_br"],
                    "history_razao": r_item["history"],
                    "valor_folha": float(f_item["amount"]),
                    "valor_razao": float(r_item["amount"]),
                    "diferenca": 0.0,
                    "observacao": "Nome e valor conferem exatamente",
                })

        # Pass 2: Same employee name with different value -> DIVERGENCIA_VALOR
        for fi, f_item in enumerate(f_list):
            if fi in matched_f:
                continue
            best_ri = None
            best_score = 0
            for ri, r_item in enumerate(r_list):
                if ri in matched_r:
                    continue
                sc = _names_match_score(f_item["name_norm"], r_item["name_norm"])
                if sc > best_score:
                    best_score = sc
                    best_ri = ri
            if best_ri is not None and best_score >= 80:
                matched_f.add(fi)
                matched_r.add(best_ri)
                r_item = r_list[best_ri]
                diff = (f_item["amount"] - r_item["amount"]).quantize(Decimal("0.01"))
                comp_div += 1
                comparison_rows.append({
                    "competence": comp,
                    "status": "DIVERGENCIA_VALOR",
                    "employee_folha": f_item["name"],
                    "employee_razao": r_item["name"],
                    "date_razao": r_item["date_br"],
                    "history_razao": r_item["history"],
                    "valor_folha": float(f_item["amount"]),
                    "valor_razao": float(r_item["amount"]),
                    "diferenca": float(diff),
                    "observacao": f"Diferença de valor entre Folha e Razão ({float(diff):+.2f})",
                })

        # Pass 3: Unmatched Folha -> SO_DOC_A
        for fi, f_item in enumerate(f_list):
            if fi not in matched_f:
                comp_so_f += 1
                obs = (
                    "Competência sem pagamentos importados no Razão"
                    if not r_list
                    else "Consta na Folha, não encontrado no Razão"
                )
                comparison_rows.append({
                    "competence": comp,
                    "status": "SO_DOC_A",
                    "employee_folha": f_item["name"],
                    "employee_razao": "",
                    "date_razao": "",
                    "history_razao": "",
                    "valor_folha": float(f_item["amount"]),
                    "valor_razao": 0.0,
                    "diferenca": float(f_item["amount"]),
                    "observacao": obs,
                })

        # Pass 4: Unmatched Razão -> SO_DOC_B
        for ri, r_item in enumerate(r_list):
            if ri not in matched_r:
                comp_so_r += 1
                comparison_rows.append({
                    "competence": comp,
                    "status": "SO_DOC_B",
                    "employee_folha": "",
                    "employee_razao": r_item["name"],
                    "date_razao": r_item["date_br"],
                    "history_razao": r_item["history"],
                    "valor_folha": 0.0,
                    "valor_razao": float(r_item["amount"]),
                    "diferenca": float(-r_item["amount"]),
                    "observacao": "Consta no Razão, não encontrado na Folha",
                })

        sum_f = sum((x["amount"] for x in f_list), Decimal("0.00")).quantize(Decimal("0.01"))
        sum_r = sum((x["amount"] for x in r_list), Decimal("0.00")).quantize(Decimal("0.01"))
        comp_diff = (sum_f - sum_r).quantize(Decimal("0.01"))
        pay_months = sorted({x["payment_month"] for x in r_list})

        competence_summaries.append({
            "competence": comp,
            "payment_month": ", ".join(pay_months) if pay_months else "-",
            "folha_count": len(f_list),
            "razao_count": len(r_list),
            "folha_total": float(sum_f),
            "razao_total": float(sum_r),
            "diferenca": float(comp_diff),
            "conciliados": comp_conc,
            "divergentes_valor": comp_div,
            "so_folha": comp_so_f,
            "so_razao": comp_so_r,
            "status": "OK" if (comp_div == 0 and comp_so_f == 0 and comp_so_r == 0) else "DIVERGENTE",
        })

        total_folha += sum_f
        total_razao += sum_r
        total_conciliados += comp_conc
        total_div_valor += comp_div
        total_so_folha += comp_so_f
        total_so_razao += comp_so_r

    return {
        "preset": "folha_x_razao_salarios",
        "preset_label": "Folha Líquidos × Razão Salários",
        "doc_a_name": doc_a_label,
        "doc_b_name": doc_b_label,
        "doc_a_label": "Relatório de Líquidos (Folha)",
        "doc_b_label": "Razão Conta Salários",
        "summary": {
            "competences_count": len(competence_summaries),
            "folha_count": len(folha_a),
            "razao_count": len(razao_b),
            "folha_total": float(total_folha.quantize(Decimal("0.01"))),
            "razao_total": float(total_razao.quantize(Decimal("0.01"))),
            "diferenca_total": float((total_folha - total_razao).quantize(Decimal("0.01"))),
            "conciliados": total_conciliados,
            "divergentes_valor": total_div_valor,
            "so_doc_a": total_so_folha,
            "so_doc_b": total_so_razao,
            "total_divergencias": total_div_valor + total_so_folha + total_so_razao,
        },
        "competences": competence_summaries,
        "rows": comparison_rows,
    }


def export_doc_compare_to_excel(result: Dict[str, Any], out_path: str) -> str:
    """Exports document comparison into a 3-sheet formatted .xlsx workbook."""
    wb = openpyxl.Workbook()

    font_header = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    font_regular = Font(name="Calibri", size=10, color="1E293B")
    font_bold = Font(name="Calibri", size=10, bold=True, color="0F172A")
    font_ok = Font(name="Calibri", size=10, bold=True, color="166534")
    font_err = Font(name="Calibri", size=10, bold=True, color="991B1B")
    font_warn = Font(name="Calibri", size=10, bold=True, color="92400E")

    fill_navy = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
    fill_red = PatternFill(start_color="991B1B", end_color="991B1B", fill_type="solid")
    fill_ok = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
    fill_err = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
    fill_warn = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
    fill_total = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
    thin = Side(style="thin", color="CBD5E1")
    border_thin = Border(left=thin, right=thin, top=thin, bottom=thin)

    # 1) Resumo por Competência
    ws_res = wb.active
    ws_res.title = "Resumo por Competencia"
    res_headers = [
        "Competência", "Mês Pagto (Razão)", "Qtd Folha", "Qtd Razão",
        "Total Folha (R$)", "Total Razão (R$)", "Diferença (R$)",
        "Conciliados", "Div. Valor", "Só na Folha", "Só no Razão", "Status",
    ]
    for ci, h in enumerate(res_headers, start=1):
        c = ws_res.cell(row=1, column=ci, value=h)
        c.font = font_header
        c.fill = fill_navy
        c.border = border_thin
        c.alignment = Alignment(horizontal="center", vertical="center")
    ws_res.row_dimensions[1].height = 24

    comps = result.get("competences") or []
    for idx, item in enumerate(comps, start=2):
        vals = [
            item.get("competence", ""),
            item.get("payment_month", "-"),
            int(item.get("folha_count", 0)),
            int(item.get("razao_count", 0)),
            float(item.get("folha_total", 0)),
            float(item.get("razao_total", 0)),
            float(item.get("diferenca", 0)),
            int(item.get("conciliados", 0)),
            int(item.get("divergentes_valor", 0)),
            int(item.get("so_folha", 0)),
            int(item.get("so_razao", 0)),
            item.get("status", ""),
        ]
        for ci, v in enumerate(vals, start=1):
            c = ws_res.cell(row=idx, column=ci, value=v)
            c.font = font_regular
            c.border = border_thin
            if ci in (5, 6, 7):
                c.number_format = "#,##0.00"
                c.alignment = Alignment(horizontal="right")
            elif ci in (1, 2, 3, 4, 8, 9, 10, 11, 12):
                c.alignment = Alignment(horizontal="center")
            if ci == 12:
                is_ok = v == "OK"
                c.font = font_ok if is_ok else font_err
                c.fill = fill_ok if is_ok else fill_err
    ws_res.freeze_panes = "A2"
    for col_l, w in zip("ABCDEFGHIJKL", [14, 18, 11, 11, 18, 18, 16, 12, 11, 12, 12, 14]):
        ws_res.column_dimensions[col_l].width = w

    def _write_rows_sheet(title: str, sheet_rows: List[Dict[str, Any]], header_fill: PatternFill):
        ws = wb.create_sheet(title=title)
        headers = [
            "Competência", "Status", "Empregado (Folha)", "Empregado (Razão)",
            "Data Pagto", "Valor Folha (R$)", "Valor Razão (R$)", "Diferença (R$)", "Observação",
        ]
        for ci, h in enumerate(headers, start=1):
            c = ws.cell(row=1, column=ci, value=h)
            c.font = font_header
            c.fill = header_fill
            c.border = border_thin
            c.alignment = Alignment(horizontal="center" if ci in (1, 2, 5) else ("right" if ci in (6, 7, 8) else "left"), vertical="center")
        ws.row_dimensions[1].height = 24

        status_labels = {
            "CONCILIADO": "CONCILIADO",
            "DIVERGENCIA_VALOR": "DIVERGÊNCIA DE VALOR",
            "SO_DOC_A": "SÓ NA FOLHA",
            "SO_DOC_B": "SÓ NO RAZÃO",
        }

        for idx, r in enumerate(sheet_rows, start=2):
            st = r.get("status", "")
            vals = [
                r.get("competence", ""),
                status_labels.get(st, st),
                r.get("employee_folha", ""),
                r.get("employee_razao", ""),
                r.get("date_razao", ""),
                float(r.get("valor_folha", 0)),
                float(r.get("valor_razao", 0)),
                float(r.get("diferenca", 0)),
                r.get("observacao", ""),
            ]
            for ci, v in enumerate(vals, start=1):
                c = ws.cell(row=idx, column=ci, value=v)
                c.font = font_regular
                c.border = border_thin
                if ci in (6, 7, 8):
                    c.number_format = "#,##0.00"
                    c.alignment = Alignment(horizontal="right")
                elif ci in (1, 2, 5):
                    c.alignment = Alignment(horizontal="center")
                if ci == 2:
                    if st == "CONCILIADO":
                        c.font = font_ok
                        c.fill = fill_ok
                    elif st == "DIVERGENCIA_VALOR":
                        c.font = font_warn
                        c.fill = fill_warn
                    else:
                        c.font = font_err
                        c.fill = fill_err

        if sheet_rows:
            last_r = len(sheet_rows) + 1
            tot_r = last_r + 1
            ws.cell(row=tot_r, column=1, value="TOTAL").alignment = Alignment(horizontal="center")
            ws.cell(row=tot_r, column=2, value=f"{len(sheet_rows)} item(ns)").alignment = Alignment(horizontal="center")
            ws.cell(row=tot_r, column=6, value=f"=SUM(F2:F{last_r})").number_format = "#,##0.00"
            ws.cell(row=tot_r, column=7, value=f"=SUM(G2:G{last_r})").number_format = "#,##0.00"
            ws.cell(row=tot_r, column=8, value=f"=SUM(H2:H{last_r})").number_format = "#,##0.00"
            for ci in range(1, 10):
                cell = ws.cell(row=tot_r, column=ci)
                cell.font = font_bold
                cell.fill = fill_total
                cell.border = border_thin

        ws.freeze_panes = "A2"
        for col_l, w in zip("ABCDEFGHI", [14, 22, 38, 34, 13, 17, 17, 16, 40]):
            ws.column_dimensions[col_l].width = w

    all_rows = result.get("rows") or []
    div_rows = [r for r in all_rows if r.get("status") != "CONCILIADO"]
    _write_rows_sheet("Divergencias", div_rows, fill_red)
    _write_rows_sheet("Conciliacao Completa", all_rows, fill_navy)

    wb.save(out_path)
    return out_path
