"""
CONCILIA AI - ASSOCIAÇÕES E CONDOMÍNIO Specialized Bank Statement Processor
Faithful Python port of `Planilha_Extrato_Associação_5.xlsm` VBA macros:
- `ConsolidarMultiplosArquivos`: consolidates all sheets from one or more uploaded
  Excel/CSV statement files into `Consolidado` (`HISTÓRICO`, `DATA`, `DÉBITO`, `CRÉDITO`).
- `TransformarConsolidado`: converts `Consolidado` into `Transformado` (`DATA`, `HISTÓRICO`, `VALOR`):
    * Col B = DATA (valid date)
    * Col A = HISTÓRICO (trimmed)
    * Col C = DÉBITO -> if non-zero (and Crédito == 0): +abs(Débito), prefix "RECEBIMENTO "
    * Col D = CRÉDITO -> if non-zero: -abs(Crédito), prefix "PAGAMENTO "
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from app.engine.elyon_processor import (
    _clean_text,
    _norm_key,
    _parse_date,
    _parse_number,
    _read_all_sheets,
)


def _detect_sheet_columns(rows: List[List[Any]]) -> Tuple[int, int, int, int, int]:
    """
    Returns (col_hist, col_date, col_debit, col_credit, start_row).
    Defaults to the exact macro layout (A=0 HISTÓRICO, B=1 DATA, C=2 DÉBITO, D=3 CRÉDITO),
    and falls back to header-label detection if Col B has no parseable dates.
    """
    # Check if standard Col B (index 1) has valid dates
    has_col_b_dates = any(
        len(r) > 1 and _parse_date(r[1]) is not None
        for r in rows[:60]
    )
    if has_col_b_dates:
        return 0, 1, 2, 3, 0

    # Fallback: detect by header labels (HISTÓRICO / DATA / DÉBITO / CRÉDITO)
    for r_idx, row in enumerate(rows[:20]):
        norm_cells = [_norm_key(c) for c in row]
        if any("data" in c for c in norm_cells) and (
            any("debito" in c for c in norm_cells) or any("credito" in c for c in norm_cells)
        ):
            c_date = next((i for i, c in enumerate(norm_cells) if "data" in c), 1)
            c_hist = next((i for i, c in enumerate(norm_cells) if "historic" in c or "descri" in c or "lancamento" in c), 0)
            c_deb = next((i for i, c in enumerate(norm_cells) if "debito" in c or c in ("deb", "d")), 2)
            c_cred = next((i for i, c in enumerate(norm_cells) if "credito" in c or c in ("cred", "c")), 3)
            return c_hist, c_date, c_deb, c_cred, r_idx + 1

    return 0, 1, 2, 3, 0


def process_associacoes_files(file_specs: List[Tuple[str, str]]) -> Dict[str, Any]:
    """
    Consolidates multiple uploaded files [(tmp_path, original_filename), ...] and
    applies `TransformarConsolidado` faithfully.
    """
    if not file_specs:
        raise ValueError("Envie ao menos um arquivo Excel (.xlsx, .xls, .xlsm) ou CSV.")

    consolidado: List[Dict[str, Any]] = []
    transformado: List[Dict[str, Any]] = []
    files_summary: List[Dict[str, Any]] = []

    total_recebimentos = Decimal("0.00")
    total_pagamentos = Decimal("0.00")
    count_recebimentos = 0
    count_pagamentos = 0

    for tmp_path, orig_name in file_specs:
        sheets = _read_all_sheets(tmp_path)
        file_rows_valid = 0
        sheets_read = 0

        for sheet_name, rows in sheets.items():
            # Ignore instruction/output tabs if user re-uploads a macro workbook
            nk_sheet = _norm_key(sheet_name)
            if nk_sheet in ("instrucoes", "transformado"):
                continue
            if not rows:
                continue
            sheets_read += 1

            c_hist, c_date, c_deb, c_cred, start_row = _detect_sheet_columns(rows)

            for r_idx in range(start_row, len(rows)):
                row = rows[r_idx]
                if not row or len(row) <= c_date:
                    continue

                d_val = _parse_date(row[c_date])
                if d_val is None:
                    continue

                hist = _clean_text(row[c_hist]) if (c_hist >= 0 and len(row) > c_hist) else ""
                deb_num = _parse_number(row[c_deb]) if (c_deb >= 0 and len(row) > c_deb) else None
                cred_num = _parse_number(row[c_cred]) if (c_cred >= 0 and len(row) > c_cred) else None

                deb_q = (deb_num if deb_num is not None else Decimal("0.00")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                cred_q = (cred_num if cred_num is not None else Decimal("0.01") * 0).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

                # Lógica do TransformarConsolidado (Col C = entrada -> RECEBIMENTO +, Col D = saída -> PAGAMENTO -),
                # com uma correção: valores já NEGATIVOS na coluna de entrada (ex.: IOF/IR estornados) viram
                # PAGAMENTO negativo, e valores negativos na coluna de saída (estornos) viram RECEBIMENTO positivo.
                # O Abs() original da macro invertia esses casos e fazia o saldo não bater com o extrato.
                valor_final = Decimal("0.00")
                tipo_prefix = ""
                origin = "NEUTRO"

                if cred_q != Decimal("0.00"):
                    valor_final = -cred_q
                elif deb_q != Decimal("0.00"):
                    valor_final = deb_q

                if valor_final < 0:
                    tipo_prefix = "PAGAMENTO "
                    origin = "PAGAMENTO"
                    total_pagamentos += valor_final
                    count_pagamentos += 1
                elif valor_final > 0:
                    tipo_prefix = "RECEBIMENTO "
                    origin = "RECEBIMENTO"
                    total_recebimentos += valor_final
                    count_recebimentos += 1

                date_iso = d_val.isoformat()
                date_br = d_val.strftime("%d/%m/%Y")
                hist_transformed = f"{tipo_prefix}{hist}".strip()

                consolidado.append({
                    "history": hist,
                    "date": date_iso,
                    "date_br": date_br,
                    "debit": float(deb_q),
                    "credit": float(cred_q),
                    "source_file": orig_name,
                    "source_sheet": sheet_name,
                })
                transformado.append({
                    "date": date_iso,
                    "date_br": date_br,
                    "history": hist_transformed,
                    "amount": float(valor_final),
                    "origin": origin,
                    "source_file": orig_name,
                })
                file_rows_valid += 1

        files_summary.append({
            "filename": orig_name,
            "sheets_read": sheets_read,
            "rows_extracted": file_rows_valid,
        })

    if not transformado:
        raise ValueError(
            "Nenhuma linha com data válida foi encontrada nos arquivos enviados. "
            "Verifique o padrão esperado: Coluna A = HISTÓRICO, Coluna B = DATA, Coluna C = DÉBITO, Coluna D = CRÉDITO."
        )

    total_liquido = (total_recebimentos + total_pagamentos).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    return {
        "company": "ASSOCIACOES_CONDOMINIO",
        "summary": {
            "files_count": len(file_specs),
            "count_total": len(transformado),
            "count_recebimentos": count_recebimentos,
            "count_pagamentos": count_pagamentos,
            "total_recebimentos": float(total_recebimentos.quantize(Decimal("0.01"))),
            "total_pagamentos": float(total_pagamentos.quantize(Decimal("0.01"))),
            "total_liquido": float(total_liquido),
        },
        "files": files_summary,
        "transformado": transformado,
        "consolidado": consolidado,
    }


def export_associacoes_to_excel(result: Dict[str, Any], out_path: str) -> str:
    """
    Exports both `Transformado` (`DATA`, `HISTÓRICO`, `VALOR`) and
    `Consolidado` (`HISTÓRICO`, `DATA`, `DÉBITO`, `CRÉDITO`, `ARQUIVO`) to .xlsx.
    """
    wb = openpyxl.Workbook()

    font_header = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    font_regular = Font(name="Calibri", size=10, color="1E293B")
    font_bold = Font(name="Calibri", size=10, bold=True, color="0F172A")
    font_ok = Font(name="Calibri", size=10, bold=True, color="166534")
    font_err = Font(name="Calibri", size=10, bold=True, color="991B1B")

    fill_navy = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
    fill_total = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")

    thin = Side(style="thin", color="CBD5E1")
    border_thin = Border(left=thin, right=thin, top=thin, bottom=thin)

    # 1. ABA TRANSFORMADO (exatamente A=DATA, B=HISTÓRICO, C=VALOR)
    ws_tr = wb.active
    ws_tr.title = "Transformado"
    for col_i, h in enumerate(["DATA", "HISTÓRICO", "VALOR"], start=1):
        c = ws_tr.cell(row=1, column=col_i, value=h)
        c.font = font_header
        c.fill = fill_navy
        c.border = border_thin
        c.alignment = Alignment(horizontal="center" if col_i == 1 else ("right" if col_i == 3 else "left"), vertical="center")
    ws_tr.row_dimensions[1].height = 24

    tr_rows = result.get("transformado", [])
    for idx, item in enumerate(tr_rows, start=2):
        d_obj = dt.date.fromisoformat(item["date"])
        c_d = ws_tr.cell(row=idx, column=1, value=d_obj)
        c_d.number_format = "dd/mm/yyyy"
        c_d.alignment = Alignment(horizontal="center")
        c_d.font = font_regular
        c_d.border = border_thin

        c_h = ws_tr.cell(row=idx, column=2, value=item["history"])
        c_h.font = font_regular
        c_h.border = border_thin

        val_f = float(item["amount"])
        c_v = ws_tr.cell(row=idx, column=3, value=val_f)
        c_v.number_format = "#,##0.00"
        c_v.alignment = Alignment(horizontal="right")
        c_v.font = font_err if val_f < 0 else (font_ok if val_f > 0 else font_regular)
        c_v.border = border_thin

    if tr_rows:
        last_r = len(tr_rows) + 1
        tot_r = last_r + 1
        ws_tr.cell(row=tot_r, column=1, value="TOTAL").alignment = Alignment(horizontal="center")
        ws_tr.cell(row=tot_r, column=2, value=f"{len(tr_rows)} lançamento(s) transformado(s)")
        c_sum = ws_tr.cell(row=tot_r, column=3, value=f"=SUM(C2:C{last_r})")
        c_sum.number_format = "#,##0.00"
        c_sum.alignment = Alignment(horizontal="right")
        for col_i in range(1, 4):
            cell = ws_tr.cell(row=tot_r, column=col_i)
            cell.font = font_bold
            cell.fill = fill_total
            cell.border = border_thin

    ws_tr.freeze_panes = "A2"
    ws_tr.column_dimensions["A"].width = 14
    ws_tr.column_dimensions["B"].width = 58.33
    ws_tr.column_dimensions["C"].width = 18

    # 2. ABA CONSOLIDADO (HISTÓRICO, DATA, DÉBITO, CRÉDITO, ARQUIVO)
    ws_con = wb.create_sheet(title="Consolidado")
    for col_i, h in enumerate(["HISTÓRICO", "DATA", "DÉBITO", "CRÉDITO", "ARQUIVO ORIGEM"], start=1):
        c = ws_con.cell(row=1, column=col_i, value=h)
        c.font = font_header
        c.fill = fill_navy
        c.border = border_thin
        c.alignment = Alignment(horizontal="center" if col_i == 2 else ("right" if col_i in (3, 4) else "left"), vertical="center")
    ws_con.row_dimensions[1].height = 24

    con_rows = result.get("consolidado", [])
    for idx, item in enumerate(con_rows, start=2):
        c_h = ws_con.cell(row=idx, column=1, value=item["history"])
        c_h.font = font_regular
        c_h.border = border_thin

        d_obj = dt.date.fromisoformat(item["date"])
        c_d = ws_con.cell(row=idx, column=2, value=d_obj)
        c_d.number_format = "dd/mm/yyyy"
        c_d.alignment = Alignment(horizontal="center")
        c_d.font = font_regular
        c_d.border = border_thin

        c_deb = ws_con.cell(row=idx, column=3, value=float(item["debit"]))
        c_deb.number_format = "#,##0.00"
        c_deb.alignment = Alignment(horizontal="right")
        c_deb.font = font_regular
        c_deb.border = border_thin

        c_cred = ws_con.cell(row=idx, column=4, value=float(item["credit"]))
        c_cred.number_format = "#,##0.00"
        c_cred.alignment = Alignment(horizontal="right")
        c_cred.font = font_regular
        c_cred.border = border_thin

        c_src = ws_con.cell(row=idx, column=5, value=item.get("source_file", ""))
        c_src.font = font_regular
        c_src.border = border_thin

    ws_con.freeze_panes = "A2"
    ws_con.column_dimensions["A"].width = 52
    ws_con.column_dimensions["B"].width = 14
    ws_con.column_dimensions["C"].width = 16
    ws_con.column_dimensions["D"].width = 16
    ws_con.column_dimensions["E"].width = 32

    wb.save(out_path)
    return out_path
