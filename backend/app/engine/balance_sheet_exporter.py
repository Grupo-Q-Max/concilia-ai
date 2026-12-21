"""
CONCILIA AI - Balance Sheet Reconciliation Excel Exporter
Generates clean, macro-faithful multi-sheet Excel workbooks with clickable internal
hyperlinks and live Excel formulas for the "Mapa de Conciliação Contábil":
1. Capa
2. Fichas de Conciliação (Índice com % de conclusão vivo e hiperlinks por conta)
3. Balancete (balancete completo com hiperlinks diretos para cada ficha criada)
4. Uma aba individual por conta analítica de Ativo (1) e Passivo/PL (2)
"""
import os
import re
from datetime import datetime
from typing import Dict, Any, List, Optional
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.formatting.rule import CellIsRule, FormulaRule
from openpyxl.worksheet.datavalidation import DataValidation

from app.engine.ole_embedder import (
    EmbeddedDocumentSpec,
    decode_base64_payload,
    embed_ole_objects_in_xlsx,
)


def sanitize_sheet_name(raw_name: str, used_names: set) -> str:
    """Sanitizes sheet name to comply with Excel limits (<= 31 chars, no invalid chars, unique)."""
    clean = re.sub(r'[:\\/?*\[\]\']', '_', str(raw_name or "")).strip()
    if not clean:
        clean = "Ficha"
    base = clean[:28]
    candidate = base
    counter = 1
    while candidate.upper() in used_names:
        suffix = f"_{counter}"
        candidate = f"{base[:31 - len(suffix)]}{suffix}"
        counter += 1
    used_names.add(candidate.upper())
    return candidate


def _quote_sheet(sheet_name: str) -> str:
    """Safely quotes a sheet name for Excel formulas and internal hyperlinks."""
    escaped = sheet_name.replace("'", "''")
    return f"'{escaped}'"


def _format_br_date(val: Any) -> str:
    """Converts YYYY-MM-DD to dd/mm/yyyy; preserves dd/mm/yyyy; defaults to today."""
    s = str(val or "").strip()
    if not s:
        return datetime.now().strftime("%d/%m/%Y")
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", s)
    if m:
        return f"{m.group(3)}/{m.group(2)}/{m.group(1)}"
    return s


def _get_float(obj: Dict[str, Any], *keys: str, default: float = 0.0) -> float:
    for k in keys:
        if k in obj and obj[k] is not None and obj[k] != "":
            try:
                return float(obj[k])
            except (ValueError, TypeError):
                continue
    return default


def export_balance_sheet_map_to_excel(
    project_data: Dict[str, Any],
    output_path: str
) -> str:
    """
    Builds a complete Excel workbook mirroring the Q-MAX reconciliation macro:
    - Capa (Razão Social, CNPJ, Período, Data, Responsável, Revisor)
    - Fichas de Conciliação (Índice com links clicáveis, % de conclusão e saldos)
    - Balancete (tabela completa com links clicáveis para cada conta/ficha criada)
    - Abas individuais por conta analítica (Ativo 1 e Passivo 2) com fórmulas vivas
    """
    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    # Color palette (clean executive + Q-MAX inspired olive/navy accents)
    navy = "1B365D"
    olive_bar = "C4D79B"
    olive_header = "D8E4BC"
    slate_light = "F8FAFC"
    slate_sub = "F1F5F9"
    link_blue = "0563C1"

    font_banner = Font(name="Calibri", size=14, bold=True, color="1E293B")
    font_title = Font(name="Calibri", size=13, bold=True, color=navy)
    font_bold = Font(name="Calibri", size=10, bold=True, color="1E293B")
    font_header_white = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    font_header_dark = Font(name="Calibri", size=10, bold=True, color="1E293B")
    font_regular = Font(name="Calibri", size=10, color="1E293B")
    font_small = Font(name="Calibri", size=9, color="64748B")
    font_link = Font(name="Calibri", size=10, bold=True, color=link_blue, underline="single")
    font_ok = Font(name="Calibri", size=10, bold=True, color="065F46")
    font_err = Font(name="Calibri", size=10, bold=True, color="991B1B")

    fill_navy = PatternFill(start_color=navy, end_color=navy, fill_type="solid")
    fill_olive_bar = PatternFill(start_color=olive_bar, end_color=olive_bar, fill_type="solid")
    fill_olive_hdr = PatternFill(start_color=olive_header, end_color=olive_header, fill_type="solid")
    fill_slate = PatternFill(start_color=slate_sub, end_color=slate_sub, fill_type="solid")
    fill_light = PatternFill(start_color=slate_light, end_color=slate_light, fill_type="solid")
    fill_ok = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
    fill_err = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")

    thin_side = Side(style="thin", color="CBD5E1")
    double_bottom = Side(style="double", color=navy)
    thin_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)
    total_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=double_bottom)

    meta = project_data.get("metadata", {}) or {}
    company = str(meta.get("company_name") or project_data.get("company_name") or "EMPRESA").strip()
    cnpj = str(meta.get("cnpj") or project_data.get("cnpj") or "").strip()
    period = str(meta.get("period") or project_data.get("period") or "").strip()
    elab_date = _format_br_date(meta.get("reconciliation_date") or meta.get("preparer_date") or meta.get("date"))
    preparer = str(meta.get("preparer") or meta.get("preparer_name") or "").strip()
    reviewer = str(meta.get("reviewer") or meta.get("reviewer_name") or "").strip()

    # Accept both `accounts` (frontend) and `balancete_rows` / `all_rows` (legacy)
    balancete_rows: List[Dict[str, Any]] = (
        project_data.get("accounts")
        or project_data.get("balancete_rows")
        or project_data.get("all_rows")
        or []
    )

    raw_fichas = project_data.get("fichas")
    if isinstance(raw_fichas, dict):
        fichas_list: List[Dict[str, Any]] = list(raw_fichas.values())
    elif isinstance(raw_fichas, list):
        fichas_list = list(raw_fichas)
    else:
        fichas_list = []

    # If fichas not explicitly passed, generate automatically from analytical Group 1 & 2 accounts
    if not fichas_list and balancete_rows:
        for acc in balancete_rows:
            cls = str(acc.get("classification", "")).strip()
            cls_clean = cls.lstrip("0")
            grp = acc.get("group")
            is_g12 = (grp in (1, 2)) or cls_clean.startswith("1") or cls_clean.startswith("2")
            if acc.get("is_analytical") and is_g12:
                fichas_list.append({
                    "code": acc.get("code", ""),
                    "classification": cls,
                    "description": acc.get("description", ""),
                    "balance_sheet_balance": _get_float(acc, "final_balance", "current_balance"),
                    "items": [],
                    "documents": [],
                })

    # Saldo Atual zerado: não cria aba/ficha de conciliação
    fichas_list = [
        f for f in fichas_list
        if round(_get_float(f, "balance_sheet_balance", "final_balance", "current_balance"), 2) != 0
    ]

    # If balancete_rows not provided, reconstruct minimal rows from fichas
    if not balancete_rows and fichas_list:
        for f in fichas_list:
            bal_v = _get_float(f, "balance_sheet_balance", "final_balance", "current_balance")
            balancete_rows.append({
                "code": f.get("code", ""),
                "classification": f.get("classification", ""),
                "description": f.get("description", ""),
                "initial_balance": 0.0,
                "debit": 0.0,
                "credit": 0.0,
                "final_balance": bal_v,
                "indicator": "D" if bal_v >= 0 else "C",
                "is_analytical": True,
            })

    used_sheet_names = set()
    CAPA_SHEET = sanitize_sheet_name("Capa", used_sheet_names)
    FICHAS_SHEET = sanitize_sheet_name("Fichas de Conciliação", used_sheet_names)
    BALANCETE_SHEET = sanitize_sheet_name("Balancete", used_sheet_names)

    # Pre-assign clean, unique sheet names and decode any binary supporting documents
    ficha_sheet_map: Dict[str, str] = {}
    for idx_f, f in enumerate(fichas_list):
        c_code = str(f.get("code") or "").strip()
        c_class = str(f.get("classification") or "").strip()
        key = c_code or f"{c_class}_{idx_f}"
        sh_name = sanitize_sheet_name(c_code if c_code else c_class, used_sheet_names)
        ficha_sheet_map[key] = sh_name
        f["_sheet_name"] = sh_name
        f["_key"] = key

        # Decode binary attachments upfront to compute dynamic drop-zone & OBSERVAÇÕES row
        decoded_docs: List[Dict[str, Any]] = []
        for d in (f.get("documents") or []):
            if not isinstance(d, dict):
                continue
            d_name = str(d.get("name") or "Documento").strip()
            file_path = d.get("_file_path")
            if file_path and isinstance(file_path, str) and os.path.isfile(file_path) and os.path.getsize(file_path) > 0:
                decoded_docs.append({"name": d_name, "bytes": b"", "file_path": file_path})
            else:
                raw_bytes = decode_base64_payload(d.get("base64") or "")
                decoded_docs.append({"name": d_name, "bytes": raw_bytes, "file_path": None})
        f["_decoded_docs"] = decoded_docs
        items_count = len(f.get("items") or [])
        item_slots = max(11, items_count)  # Padrão: 11 linhas (12..22), expande automaticamente se usuário incluir mais
        last_item_row = 12 + item_slots - 1
        soma_row = last_item_row + 1       # 23 (padrão)
        conc_row = soma_row + 1            # 24 (padrão)
        bal_sheet_row = conc_row + 1       # 25 (padrão)
        conf_row = bal_sheet_row + 1       # 26 (padrão)
        doc_row = conf_row + 2             # 28 (padrão)
        binary_count = sum(1 for d in decoded_docs if d["bytes"] or d.get("file_path"))
        icon_rows = max(1, (binary_count + 4) // 5)
        obj_start_row = doc_row + 1        # 29 (padrão)
        obj_end_row = obj_start_row + icon_rows * 4  # 33 (padrão)
        hint_row = obj_end_row + 1         # 34 (padrão)
        obs_start_row = hint_row + 2       # 36 (padrão)
        f["_item_slots"] = item_slots
        f["_last_item_row"] = last_item_row
        f["_soma_row"] = soma_row
        f["_conc_row"] = conc_row
        f["_bal_sheet_row"] = bal_sheet_row
        f["_conf_row"] = conf_row
        f["_doc_row"] = doc_row
        f["_obj_start_row"] = obj_start_row
        f["_obj_end_row"] = obj_end_row
        f["_hint_row"] = hint_row
        f["_obs_row"] = obs_start_row

    # Pre-map row numbers in Balancete sheet (data starts at row 6)
    bal_row_by_key: Dict[str, int] = {}
    bal_row_by_class: Dict[str, int] = {}
    for idx_b, b in enumerate(balancete_rows):
        row_num = 6 + idx_b
        code_b = str(b.get("code") or "").strip()
        class_b = str(b.get("classification") or "").strip()
        if code_b and code_b not in bal_row_by_key:
            bal_row_by_key[code_b] = row_num
        if class_b and class_b not in bal_row_by_class:
            bal_row_by_class[class_b] = row_num

    # =========================================================================
    # 1. ABA CAPA
    # =========================================================================
    ws_capa = wb.create_sheet(title=CAPA_SHEET)
    ws_capa.views.sheetView[0].showGridLines = True

    ws_capa.merge_cells("B2:E2")
    ws_capa["B2"] = "MAPA DE CONCILIAÇÃO CONTÁBIL"
    ws_capa["B2"].font = font_banner
    ws_capa["B2"].fill = fill_olive_bar
    ws_capa["B2"].alignment = Alignment(horizontal="center", vertical="center")
    ws_capa.row_dimensions[2].height = 28

    ws_capa["B3"] = "Informações Gerais Extraídas do Balancete"
    ws_capa["B3"].font = font_small

    capa_fields = [
        ("Razão Social:", company),
        ("CNPJ:", cnpj),
        ("Período:", period),
        ("Data de Elaboração:", elab_date),
        ("Responsável pela Conciliação:", preparer),
        ("Revisor:", reviewer),
        ("Total de Fichas Criadas (Ativo e Passivo):", len(fichas_list)),
    ]

    r_capa = 5
    for label, val in capa_fields:
        ws_capa[f"B{r_capa}"] = label
        ws_capa[f"B{r_capa}"].font = font_bold
        ws_capa[f"B{r_capa}"].fill = fill_slate
        ws_capa[f"B{r_capa}"].border = thin_border
        ws_capa.merge_cells(start_row=r_capa, start_column=2, end_row=r_capa, end_column=3)

        ws_capa[f"D{r_capa}"] = val
        ws_capa[f"D{r_capa}"].font = font_regular
        ws_capa[f"D{r_capa}"].border = thin_border
        ws_capa.merge_cells(start_row=r_capa, start_column=4, end_row=r_capa, end_column=5)
        ws_capa[f"E{r_capa}"].border = thin_border
        ws_capa[f"C{r_capa}"].border = thin_border
        ws_capa.row_dimensions[r_capa].height = 22
        r_capa += 1

    # Quick navigation links on Capa
    r_nav = r_capa + 1
    ws_capa[f"B{r_nav}"] = "Acesso Rápido:"
    ws_capa[f"B{r_nav}"].font = font_bold

    link_fichas = ws_capa[f"D{r_nav}"]
    link_fichas.value = "→ Abrir Fichas de Conciliação (Índice)"
    link_fichas.hyperlink = f"#{_quote_sheet(FICHAS_SHEET)}!A1"
    link_fichas.font = font_link

    link_bal = ws_capa[f"D{r_nav + 1}"]
    link_bal.value = "→ Abrir Aba Balancete"
    link_bal.hyperlink = f"#{_quote_sheet(BALANCETE_SHEET)}!A1"
    link_bal.font = font_link

    ws_capa.column_dimensions["A"].width = 4
    ws_capa.column_dimensions["B"].width = 24
    ws_capa.column_dimensions["C"].width = 16
    ws_capa.column_dimensions["D"].width = 34
    ws_capa.column_dimensions["E"].width = 24

    # =========================================================================
    # 2. ABA FICHAS DE CONCILIAÇÃO (ÍNDICE COM LINKS E % DE CONCLUSÃO)
    # =========================================================================
    ws_idx = wb.create_sheet(title=FICHAS_SHEET)
    ws_idx.views.sheetView[0].showGridLines = True

    ws_idx.merge_cells("B1:I1")
    ws_idx["B1"] = "Fichas de Conciliação"
    ws_idx["B1"].font = font_banner
    ws_idx["B1"].fill = fill_olive_bar
    ws_idx["B1"].alignment = Alignment(horizontal="center", vertical="center")
    ws_idx.row_dimensions[1].height = 28

    # Navigation links back to Capa and Balancete
    lnk_capa = ws_idx["B2"]
    lnk_capa.value = "← Voltar para Capa"
    lnk_capa.hyperlink = f"#{_quote_sheet(CAPA_SHEET)}!A1"
    lnk_capa.font = font_link

    lnk_bal2 = ws_idx["D2"]
    lnk_bal2.value = "→ Ir para Balancete"
    lnk_bal2.hyperlink = f"#{_quote_sheet(BALANCETE_SHEET)}!A1"
    lnk_bal2.font = font_link

    # % DE CONCLUSÃO box (top-right, matching screenshot!)
    ws_idx["G2"] = "% DE CONCLUSÃO"
    ws_idx["G2"].font = font_bold
    ws_idx["G2"].fill = fill_olive_bar
    ws_idx["G2"].alignment = Alignment(horizontal="center", vertical="center")
    ws_idx["G2"].border = thin_border

    last_idx_row = 5 + len(fichas_list)
    if fichas_list:
        ws_idx["G3"] = f'=IFERROR(COUNTIF(F6:F{last_idx_row},"CONCILIADA")/COUNTA(B6:B{last_idx_row}),0)'
    else:
        ws_idx["G3"] = 0
    ws_idx["G3"].font = Font(name="Calibri", size=12, bold=True, color=navy)
    ws_idx["G3"].fill = fill_olive_hdr
    ws_idx["G3"].number_format = "0%"
    ws_idx["G3"].alignment = Alignment(horizontal="center", vertical="center")
    ws_idx["G3"].border = thin_border
    ws_idx.row_dimensions[3].height = 22

    # Table Headers (Row 5)
    idx_headers = ["CONTA", "CÓDIGO", "DESCRIÇÃO DA CONTA", "D/C", "CONCILIADA?", "SALDO", "OBSERVAÇÕES", "DOC. SUPORTE"]
    for col_i, h in enumerate(idx_headers, start=2):
        cell = ws_idx.cell(row=5, column=col_i, value=h)
        cell.font = font_header_dark
        cell.fill = fill_olive_bar
        cell.border = thin_border
        cell.alignment = Alignment(
            horizontal="center" if col_i in (3, 5, 6) else ("right" if col_i == 7 else "left"),
            vertical="center"
        )
    ws_idx.row_dimensions[5].height = 22

    r_idx = 6
    for f in fichas_list:
        c_code = str(f.get("code") or "").strip()
        c_class = str(f.get("classification") or "").strip()
        c_desc = str(f.get("description") or "").strip()
        bal_num = _get_float(f, "balance_sheet_balance", "final_balance", "current_balance")
        sh_name = f["_sheet_name"]
        q_sh = _quote_sheet(sh_name)
        bal_row = bal_row_by_key.get(c_code) or bal_row_by_class.get(c_class)

        c_conta = ws_idx.cell(row=r_idx, column=2, value=c_class)
        c_conta.font = font_regular

        # Blue clickable hyperlink on CÓDIGO (just like the screenshot!)
        c_cod = ws_idx.cell(row=r_idx, column=3, value=c_code or sh_name)
        c_cod.hyperlink = f"#{q_sh}!A1"
        c_cod.font = font_link
        c_cod.alignment = Alignment(horizontal="center")

        c_dsc = ws_idx.cell(row=r_idx, column=4, value=c_desc)
        c_dsc.font = font_regular

        c_dc = ws_idx.cell(row=r_idx, column=5, value="D" if bal_num >= 0 else "C")
        c_dc.font = font_bold
        c_dc.alignment = Alignment(horizontal="center")

        # Live formula referencing the account sheet's status cell (C9)
        c_conc = ws_idx.cell(
            row=r_idx,
            column=6,
            value=f'=IF({q_sh}!C9="CONTA CONCILIADA","CONCILIADA","PENDENTE")'
        )
        c_conc.font = font_bold
        c_conc.alignment = Alignment(horizontal="center")

        # Live formula referencing Balancete sheet's Saldo Atual (column H)
        c_sal = ws_idx.cell(
            row=r_idx,
            column=7,
            value=f"={_quote_sheet(BALANCETE_SHEET)}!H{bal_row}" if bal_row else bal_num
        )
        c_sal.font = font_regular
        c_sal.number_format = "#,##0.00"
        c_sal.alignment = Alignment(horizontal="right")

        # OBSERVAÇÕES: espelha o campo OBSERVAÇÕES da aba individual da conta
        obs_row_ref = f["_obs_row"]
        c_obs = ws_idx.cell(
            row=r_idx,
            column=8,
            value=f'=IF(LEN(TRIM({q_sh}!C{obs_row_ref}))=0,"",{q_sh}!C{obs_row_ref})'
        )
        c_obs.font = font_regular
        c_obs.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)

        # DOC. SUPORTE: espelha nome/link ou indicação de Objeto Anexado
        doc_row_ref = f["_doc_row"]
        c_doc = ws_idx.cell(
            row=r_idx,
            column=9,
            value=f'=IF(LEN(TRIM({q_sh}!C{doc_row_ref}))>0,{q_sh}!C{doc_row_ref},IF(UPPER(TRIM({q_sh}!E{doc_row_ref}))="SIM","Objeto Anexado",""))'
        )
        c_doc.font = font_regular
        c_doc.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)

        for col_i in range(2, 10):
            ws_idx.cell(row=r_idx, column=col_i).border = thin_border

        r_idx += 1

    # Conditional formatting on CONCILIADA? column
    if fichas_list:
        status_range = f"F6:F{last_idx_row}"
        ws_idx.conditional_formatting.add(
            status_range,
            CellIsRule(operator="equal", formula=['"CONCILIADA"'], fill=fill_ok, font=font_ok)
        )
        ws_idx.conditional_formatting.add(
            status_range,
            CellIsRule(operator="equal", formula=['"PENDENTE"'], fill=fill_err, font=font_err)
        )

    ws_idx.freeze_panes = "B6"
    ws_idx.column_dimensions["A"].width = 4
    ws_idx.column_dimensions["B"].width = 22
    ws_idx.column_dimensions["C"].width = 14
    ws_idx.column_dimensions["D"].width = 44
    ws_idx.column_dimensions["E"].width = 8
    ws_idx.column_dimensions["F"].width = 18
    ws_idx.column_dimensions["G"].width = 20
    ws_idx.column_dimensions["H"].width = 46
    ws_idx.column_dimensions["I"].width = 34

    # =========================================================================
    # 3. ABA BALANCETE (BALANCETE ANEXADO + LINKS CLICÁVEIS PARA AS FICHAS)
    # =========================================================================
    ws_bal = wb.create_sheet(title=BALANCETE_SHEET)
    ws_bal.views.sheetView[0].showGridLines = True

    ws_bal.merge_cells("B1:K1")
    ws_bal["B1"] = "BALANCETE DE VERIFICAÇÃO"
    ws_bal["B1"].font = font_banner
    ws_bal["B1"].fill = fill_olive_bar
    ws_bal["B1"].alignment = Alignment(horizontal="center", vertical="center")
    ws_bal.row_dimensions[1].height = 28

    ws_bal["B2"] = f"{company} • CNPJ: {cnpj or 'N/I'} • Período: {period or 'N/I'}"
    ws_bal["B2"].font = font_small

    lnk_idx_from_bal = ws_bal["J2"]
    lnk_idx_from_bal.value = "→ Ver Fichas de Conciliação"
    lnk_idx_from_bal.hyperlink = f"#{_quote_sheet(FICHAS_SHEET)}!A1"
    lnk_idx_from_bal.font = font_link

    bal_headers = [
        "Código", "Classificação", "Descrição da Conta",
        "Saldo Anterior", "Débito", "Crédito", "Saldo Atual",
        "D/C", "Ficha (Link)", "Status"
    ]
    for col_i, h in enumerate(bal_headers, start=2):
        cell = ws_bal.cell(row=5, column=col_i, value=h)
        cell.font = font_header_white
        cell.fill = fill_navy
        cell.border = thin_border
        cell.alignment = Alignment(
            horizontal="center" if col_i in (2, 9, 10, 11) else ("right" if col_i in (5, 6, 7, 8) else "left"),
            vertical="center"
        )
    ws_bal.row_dimensions[5].height = 22

    fichas_by_code = {str(f.get("code") or "").strip(): f for f in fichas_list if f.get("code")}
    fichas_by_class = {str(f.get("classification") or "").strip(): f for f in fichas_list if f.get("classification")}

    r_bal = 6
    for b in balancete_rows:
        code_b = str(b.get("code") or "").strip()
        class_b = str(b.get("classification") or "").strip()
        desc_b = str(b.get("description") or "").strip()
        init_b = _get_float(b, "initial_balance")
        deb_b = _get_float(b, "debit")
        cred_b = _get_float(b, "credit")
        cur_b = _get_float(b, "final_balance", "current_balance")
        is_ana = bool(b.get("is_analytical"))

        f_match = fichas_by_code.get(code_b) or (fichas_by_class.get(class_b) if is_ana else None)

        c_cod = ws_bal.cell(row=r_bal, column=2, value=code_b)
        c_cod.alignment = Alignment(horizontal="center")

        c_cls = ws_bal.cell(row=r_bal, column=3, value=class_b)
        c_dsc = ws_bal.cell(row=r_bal, column=4, value=desc_b)

        c_init = ws_bal.cell(row=r_bal, column=5, value=init_b)
        c_init.number_format = "#,##0.00"
        c_deb = ws_bal.cell(row=r_bal, column=6, value=deb_b)
        c_deb.number_format = "#,##0.00"
        c_cred = ws_bal.cell(row=r_bal, column=7, value=cred_b)
        c_cred.number_format = "#,##0.00"
        c_cur = ws_bal.cell(row=r_bal, column=8, value=cur_b)
        c_cur.number_format = "#,##0.00"

        c_dc = ws_bal.cell(row=r_bal, column=9, value="D" if cur_b >= 0 else "C")
        c_dc.alignment = Alignment(horizontal="center")

        c_lnk = ws_bal.cell(row=r_bal, column=10)
        c_lnk.alignment = Alignment(horizontal="center")
        c_st = ws_bal.cell(row=r_bal, column=11)
        c_st.alignment = Alignment(horizontal="center")

        if f_match:
            q_sh = _quote_sheet(f_match["_sheet_name"])
            # Clickable hyperlink on BOTH Código and Ficha (Link) columns!
            c_cod.hyperlink = f"#{q_sh}!A1"
            c_cod.font = font_link
            c_lnk.value = f"Abrir Ficha ({f_match['_sheet_name']})"
            c_lnk.hyperlink = f"#{q_sh}!A1"
            c_lnk.font = font_link
            c_st.value = f"={q_sh}!C9"
            c_st.font = font_bold
        else:
            c_cod.font = font_bold if not is_ana else font_regular
            c_lnk.value = "-"
            c_lnk.font = font_small
            c_st.value = "-"
            c_st.font = font_small

        row_font = font_bold if not is_ana else font_regular
        for col_i in range(2, 12):
            cell = ws_bal.cell(row=r_bal, column=col_i)
            cell.border = thin_border
            if not is_ana:
                cell.fill = fill_light
            if col_i not in (2, 10, 11):
                cell.font = row_font

        r_bal += 1

    if balancete_rows:
        bal_status_range = f"K6:K{r_bal - 1}"
        ws_bal.conditional_formatting.add(
            bal_status_range,
            CellIsRule(operator="equal", formula=['"CONTA CONCILIADA"'], fill=fill_ok, font=font_ok)
        )
        ws_bal.conditional_formatting.add(
            bal_status_range,
            CellIsRule(operator="equal", formula=['"PENDÊNCIA DE CONCILIAÇÃO"'], fill=fill_err, font=font_err)
        )
        ws_bal.conditional_formatting.add(
            bal_status_range,
            CellIsRule(operator="equal", formula=['"PENDÊNCIA DE DOC. SUPORTE / OBSERVAÇÃO"'], fill=fill_err, font=font_err)
        )

    ws_bal.freeze_panes = "B6"
    ws_bal.column_dimensions["A"].width = 4
    ws_bal.column_dimensions["B"].width = 12
    ws_bal.column_dimensions["C"].width = 20
    ws_bal.column_dimensions["D"].width = 42
    ws_bal.column_dimensions["E"].width = 16
    ws_bal.column_dimensions["F"].width = 16
    ws_bal.column_dimensions["G"].width = 16
    ws_bal.column_dimensions["H"].width = 16
    ws_bal.column_dimensions["I"].width = 6
    ws_bal.column_dimensions["J"].width = 22
    ws_bal.column_dimensions["K"].width = 28

    # =========================================================================
    # 4. ABAS INDIVIDUAIS DAS FICHAS DE CONCILIAÇÃO (UMA POR CONTA ANALÍTICA)
    # =========================================================================
    ref_date_default = period.split("-")[-1].strip() if "-" in period else elab_date
    q_capa = _quote_sheet(CAPA_SHEET)
    q_bal = _quote_sheet(BALANCETE_SHEET)
    q_fichas = _quote_sheet(FICHAS_SHEET)
    ole_specs: List[EmbeddedDocumentSpec] = []

    fill_amber = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
    font_amber = Font(name="Calibri", size=10, bold=True, color="92400E")
    fill_dropzone = PatternFill(start_color="FFFDF5", end_color="FFFDF5", fill_type="solid")
    dashed_side = Side(style="dashed", color="94A3B8")
    dropzone_border = Border(left=dashed_side, right=dashed_side, top=dashed_side, bottom=dashed_side)

    for f in fichas_list:
        c_code = str(f.get("code") or "").strip()
        c_class = str(f.get("classification") or "").strip()
        c_desc = str(f.get("description") or "Valor Incorreto").strip()
        bal_num = _get_float(f, "balance_sheet_balance", "final_balance", "current_balance")
        sh_title = f["_sheet_name"]
        bal_row = bal_row_by_key.get(c_code) or bal_row_by_class.get(c_class)

        ws_f = wb.create_sheet(title=sh_title)
        ws_f.views.sheetView[0].showGridLines = True

        # Top banner
        ws_f.merge_cells("B1:E1")
        ws_f["B1"] = f"FICHA DE CONCILIAÇÃO — {c_code} | {c_desc}"
        ws_f["B1"].font = font_banner
        ws_f["B1"].fill = fill_olive_bar
        ws_f["B1"].alignment = Alignment(horizontal="center", vertical="center")
        ws_f.row_dimensions[1].height = 26

        # Return hyperlinks
        back_idx = ws_f["B2"]
        back_idx.value = "← Fichas de Conciliação"
        back_idx.hyperlink = f"#{q_fichas}!A1"
        back_idx.font = font_link

        back_bal = ws_f["C2"]
        back_bal.value = "← Voltar para Balancete"
        back_bal.hyperlink = f"#{q_bal}!B{bal_row}" if bal_row else f"#{q_bal}!A1"
        back_bal.font = font_link

        # Metadata header dynamically linked to Capa
        ws_f["B4"] = "Empresa:"
        ws_f["B4"].font = font_bold
        ws_f["C4"] = f"={q_capa}!D5"
        ws_f["C4"].font = font_bold
        ws_f["D4"] = "Período:"
        ws_f["D4"].font = font_bold
        ws_f["E4"] = f"={q_capa}!D7"
        ws_f["E4"].font = font_regular

        ws_f["B5"] = "Nº da Conta:"
        ws_f["B5"].font = font_bold
        ws_f["C5"] = c_class
        ws_f["C5"].font = font_bold
        ws_f["D5"] = "Código:"
        ws_f["D5"].font = font_bold
        ws_f["E5"] = c_code
        ws_f["E5"].font = font_bold

        ws_f["B6"] = "Nome da Conta:"
        ws_f["B6"].font = font_bold
        ws_f["C6"] = c_desc
        ws_f["C6"].font = font_bold
        ws_f["D6"] = "Data:"
        ws_f["D6"].font = font_bold
        ws_f["E6"] = f"={q_capa}!D8"
        ws_f["E6"].font = font_regular

        ws_f["B7"] = "Responsável:"
        ws_f["B7"].font = font_bold
        ws_f["C7"] = f"={q_capa}!D9"
        ws_f["C7"].font = font_regular
        ws_f["D7"] = "Revisor:"
        ws_f["D7"].font = font_bold
        ws_f["E7"] = f"={q_capa}!D10"
        ws_f["E7"].font = font_regular

        for r_hdr in range(4, 8):
            for col_x in ("B", "C", "D", "E"):
                ws_f[f"{col_x}{r_hdr}"].border = thin_border
                if col_x in ("B", "D"):
                    ws_f[f"{col_x}{r_hdr}"].fill = fill_slate

        # STATUS DA CONCILIAÇÃO (Row 9 — live formula checking D26 and E26!)
        ws_f["B9"] = "STATUS:"
        ws_f["B9"].font = font_bold
        ws_f["B9"].fill = fill_slate
        ws_f["B9"].border = thin_border

        last_item_row = f["_last_item_row"]
        soma_row = f["_soma_row"]
        conc_row = f["_conc_row"]
        bal_sheet_row = f["_bal_sheet_row"]
        conf_row = f["_conf_row"]
        doc_row = f["_doc_row"]
        obs_start_row = f["_obs_row"]

        ws_f.merge_cells("C9:E9")
        ws_f["C9"] = (
            f'=IF(AND(ROUND(D{conf_row},2)=0,ROUND(E{conf_row},2)=0),'
            f'IF(OR(LEN(TRIM(C{doc_row}))>0,UPPER(TRIM(E{doc_row}))="SIM",LEN(TRIM(C{obs_start_row}))>0),'
            '"CONTA CONCILIADA","PENDÊNCIA DE DOC. SUPORTE / OBSERVAÇÃO"),'
            '"PENDÊNCIA DE CONCILIAÇÃO")'
        )
        ws_f["C9"].font = font_bold
        ws_f["C9"].alignment = Alignment(horizontal="center", vertical="center")
        for col_x in ("C", "D", "E"):
            ws_f[f"{col_x}9"].border = thin_border
        ws_f.row_dimensions[9].height = 24

        ws_f.conditional_formatting.add(
            "C9:E9",
            CellIsRule(operator="equal", formula=['"CONTA CONCILIADA"'], fill=fill_ok, font=font_ok)
        )
        ws_f.conditional_formatting.add(
            "C9:E9",
            CellIsRule(operator="equal", formula=['"PENDÊNCIA DE CONCILIAÇÃO"'], fill=fill_err, font=font_err)
        )
        ws_f.conditional_formatting.add(
            "C9:E9",
            CellIsRule(operator="equal", formula=['"PENDÊNCIA DE DOC. SUPORTE / OBSERVAÇÃO"'], fill=fill_err, font=font_err)
        )

        # Table Headers (Row 11)
        tbl_headers = ["DATA", "HISTÓRICO", "DÉBITO (R$)", "CRÉDITO (R$)"]
        for col_i, h in enumerate(tbl_headers, start=2):
            cell = ws_f.cell(row=11, column=col_i, value=h)
            cell.font = font_header_white
            cell.fill = fill_navy
            cell.border = thin_border
            cell.alignment = Alignment(horizontal="center" if col_i in (2, 4, 5) else "left", vertical="center")
        ws_f.row_dimensions[11].height = 22

        # Rows 12..last_item_row (padrão 12..22 = 11 linhas editáveis, expandindo automaticamente se houver mais itens)
        items = f.get("items") or []
        first_item = items[0] if items else {}
        first_date = str(first_item.get("date") or ref_date_default).strip()
        if items:
            raw_first_desc = first_item.get("description") if first_item.get("description") is not None else first_item.get("history")
            first_desc = str(raw_first_desc or "").strip() or "SALDO CONFORME DOC. SUPORTE"
        else:
            first_desc = "SALDO CONFORME DOC. SUPORTE"
        first_deb = _get_float(first_item, "debit", default=0.0) if first_item else 0.0
        first_cred = _get_float(first_item, "credit", default=0.0) if first_item else 0.0

        ws_f["B12"] = first_date
        ws_f["B12"].alignment = Alignment(horizontal="center")
        ws_f["C12"] = first_desc
        ws_f["D12"] = first_deb if first_deb != 0 else None
        ws_f["D12"].number_format = "#,##0.00"
        ws_f["E12"] = first_cred if first_cred != 0 else None
        ws_f["E12"].number_format = "#,##0.00"
        for col_x in ("B", "C", "D", "E"):
            ws_f[f"{col_x}12"].border = thin_border
            ws_f[f"{col_x}12"].font = font_regular

        for r_item in range(13, last_item_row + 1):
            idx_it = r_item - 12
            it = items[idx_it] if idx_it < len(items) else {}
            ws_f[f"B{r_item}"] = str(it.get("date") or "").strip() if it else ""
            ws_f[f"B{r_item}"].alignment = Alignment(horizontal="center")
            ws_f[f"C{r_item}"] = str(it.get("description") or it.get("history") or "").strip() if it else ""
            d_v = _get_float(it, "debit", default=0.0) if it else 0.0
            c_v = _get_float(it, "credit", default=0.0) if it else 0.0
            ws_f[f"D{r_item}"] = d_v if d_v != 0 else None
            ws_f[f"D{r_item}"].number_format = "#,##0.00"
            ws_f[f"E{r_item}"] = c_v if c_v != 0 else None
            ws_f[f"E{r_item}"].number_format = "#,##0.00"
            for col_x in ("B", "C", "D", "E"):
                ws_f[f"{col_x}{r_item}"].border = thin_border
                ws_f[f"{col_x}{r_item}"].font = font_regular

        # SOMA
        ws_f[f"C{soma_row}"] = "SOMA"
        ws_f[f"C{soma_row}"].font = font_bold
        ws_f[f"D{soma_row}"] = f"=SUM(D12:D{last_item_row})"
        ws_f[f"D{soma_row}"].font = font_bold
        ws_f[f"D{soma_row}"].number_format = "#,##0.00"
        ws_f[f"E{soma_row}"] = f"=SUM(E12:E{last_item_row})"
        ws_f[f"E{soma_row}"].font = font_bold
        ws_f[f"E{soma_row}"].number_format = "#,##0.00"
        for col_x in ("B", "C", "D", "E"):
            ws_f[f"{col_x}{soma_row}"].border = thin_border
            ws_f[f"{col_x}{soma_row}"].fill = fill_slate

        # SALDO DA CONCILIAÇÃO
        ws_f[f"C{conc_row}"] = "SALDO DA CONCILIAÇÃO"
        ws_f[f"C{conc_row}"].font = font_bold
        ws_f[f"D{conc_row}"] = f"=IF(D{soma_row}>E{soma_row},D{soma_row}-E{soma_row},0)"
        ws_f[f"D{conc_row}"].font = font_bold
        ws_f[f"D{conc_row}"].number_format = "#,##0.00"
        ws_f[f"E{conc_row}"] = f"=IF(E{soma_row}>D{soma_row},E{soma_row}-D{soma_row},0)"
        ws_f[f"E{conc_row}"].font = font_bold
        ws_f[f"E{conc_row}"].number_format = "#,##0.00"
        for col_x in ("B", "C", "D", "E"):
            ws_f[f"{col_x}{conc_row}"].border = thin_border

        # SALDO DO BALANCETE (linked live to Balancete sheet!)
        ws_f[f"C{bal_sheet_row}"] = "SALDO DO BALANCETE"
        ws_f[f"C{bal_sheet_row}"].font = font_bold
        if bal_row:
            ws_f[f"D{bal_sheet_row}"] = f"=IF({q_bal}!H{bal_row}>=0,ABS({q_bal}!H{bal_row}),0)"
            ws_f[f"E{bal_sheet_row}"] = f"=IF({q_bal}!H{bal_row}<0,ABS({q_bal}!H{bal_row}),0)"
        else:
            ws_f[f"D{bal_sheet_row}"] = abs(bal_num) if bal_num >= 0 else 0.0
            ws_f[f"E{bal_sheet_row}"] = abs(bal_num) if bal_num < 0 else 0.0
        ws_f[f"D{bal_sheet_row}"].font = font_bold
        ws_f[f"D{bal_sheet_row}"].number_format = "#,##0.00"
        ws_f[f"E{bal_sheet_row}"].font = font_bold
        ws_f[f"E{bal_sheet_row}"].number_format = "#,##0.00"
        for col_x in ("B", "C", "D", "E"):
            ws_f[f"{col_x}{bal_sheet_row}"].border = thin_border
            ws_f[f"{col_x}{bal_sheet_row}"].fill = fill_slate

        # CONFERÊNCIA [FICHA] - [BALANCETE]
        ws_f[f"C{conf_row}"] = "CONFERÊNCIA [FICHA] − [BALANCETE]"
        ws_f[f"C{conf_row}"].font = font_bold
        ws_f[f"D{conf_row}"] = f"=ROUND(D{conc_row}-D{bal_sheet_row},2)"
        ws_f[f"D{conf_row}"].font = font_bold
        ws_f[f"D{conf_row}"].number_format = "#,##0.00"
        ws_f[f"E{conf_row}"] = f"=ROUND(E{conc_row}-E{bal_sheet_row},2)"
        ws_f[f"E{conf_row}"].font = font_bold
        ws_f[f"E{conf_row}"].number_format = "#,##0.00"
        for col_x in ("B", "C", "D", "E"):
            ws_f[f"{col_x}{conf_row}"].border = total_border

        ws_f.conditional_formatting.add(
            f"D{conf_row}:E{conf_row}",
            CellIsRule(operator="equal", formula=["0"], fill=fill_ok, font=font_ok)
        )
        ws_f.conditional_formatting.add(
            f"D{conf_row}:E{conf_row}",
            CellIsRule(operator="notEqual", formula=["0"], fill=fill_err, font=font_err)
        )

        # DOCUMENTO SUPORTE (doc_row), ÁREA DE OBJETO/ARQUIVO ANEXADO e OBSERVAÇÕES
        fill_input = PatternFill(start_color="FFF9DB", end_color="FFF9DB", fill_type="solid")
        decoded_docs = f.get("_decoded_docs") or []
        doc_names_list = [d["name"] for d in decoded_docs if d.get("name")]
        support_note = str(f.get("support_doc_note") or "").strip()
        if support_note and support_note not in doc_names_list:
            doc_names_list.append(support_note)
        doc_names = "; ".join(doc_names_list)
        has_attached_files = len(decoded_docs) > 0

        ws_f[f"B{doc_row}"] = "DOCUMENTO SUPORTE:"
        ws_f[f"B{doc_row}"].font = font_bold
        ws_f[f"B{doc_row}"].fill = fill_slate
        ws_f[f"B{doc_row}"].border = thin_border
        ws_f[f"B{doc_row}"].alignment = Alignment(horizontal="left", vertical="center")

        ws_f[f"C{doc_row}"] = doc_names or None
        ws_f[f"C{doc_row}"].font = font_regular
        ws_f[f"C{doc_row}"].fill = fill_input
        ws_f[f"C{doc_row}"].border = thin_border
        ws_f[f"C{doc_row}"].alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)

        ws_f[f"D{doc_row}"] = "OBJETO ANEXADO:"
        ws_f[f"D{doc_row}"].font = font_bold
        ws_f[f"D{doc_row}"].fill = fill_slate
        ws_f[f"D{doc_row}"].border = thin_border
        ws_f[f"D{doc_row}"].alignment = Alignment(horizontal="right", vertical="center")

        ws_f[f"E{doc_row}"] = "SIM" if has_attached_files else "NÃO"
        ws_f[f"E{doc_row}"].font = font_ok if has_attached_files else font_amber
        ws_f[f"E{doc_row}"].fill = fill_ok if has_attached_files else fill_amber
        ws_f[f"E{doc_row}"].border = thin_border
        ws_f[f"E{doc_row}"].alignment = Alignment(horizontal="center", vertical="center")
        ws_f.row_dimensions[doc_row].height = 24

        # Dropdown SIM / NÃO em E{doc_row} para o contador sinalizar com 1 clique quando inserir Objeto manualmente no Excel
        dv_obj = DataValidation(type="list", formula1='"SIM,NÃO"', allow_blank=True)
        dv_obj.promptTitle = "Objeto / Arquivo Anexado"
        dv_obj.prompt = "Selecione SIM quando anexar o Documento Suporte como Objeto no quadro abaixo."
        ws_f.add_data_validation(dv_obj)
        dv_obj.add(f"E{doc_row}")

        ws_f.conditional_formatting.add(
            f"E{doc_row}",
            CellIsRule(operator="equal", formula=['"SIM"'], fill=fill_ok, font=font_ok)
        )
        ws_f.conditional_formatting.add(
            f"E{doc_row}",
            CellIsRule(operator="equal", formula=['"NÃO"'], fill=fill_amber, font=font_amber)
        )

        # Quadro dedicado para os ícones de Objeto/Arquivo anexado (sem sobrepor texto nem Observações!)
        obj_start_row = f["_obj_start_row"]
        obj_end_row = f["_obj_end_row"]
        hint_row = f["_hint_row"]
        obs_end_row = obs_start_row + 3

        ws_f.merge_cells(f"B{obj_start_row}:B{obj_end_row}")
        ws_f[f"B{obj_start_row}"] = "ARQUIVO / OBJETO\n(DOC. SUPORTE):"
        ws_f[f"B{obj_start_row}"].font = font_bold
        ws_f[f"B{obj_start_row}"].alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)

        ws_f.merge_cells(f"C{obj_start_row}:E{obj_end_row}")
        ws_f[f"C{obj_start_row}"].alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)

        for r_obj in range(obj_start_row, obj_end_row + 1):
            ws_f.row_dimensions[r_obj].height = 20
            ws_f[f"B{r_obj}"].fill = fill_slate
            ws_f[f"B{r_obj}"].border = thin_border
            for col_x in ("C", "D", "E"):
                ws_f[f"{col_x}{r_obj}"].fill = fill_dropzone
                # Dashed outer box border for the drop zone
                ws_f[f"{col_x}{r_obj}"].border = Border(
                    left=dashed_side if col_x == "C" else None,
                    right=dashed_side if col_x == "E" else None,
                    top=dashed_side if r_obj == obj_start_row else None,
                    bottom=dashed_side if r_obj == obj_end_row else None,
                )

        # Register real OLE Package Objects to be embedded inside C{obj_start_row}:E{obj_end_row}
        slot_idx = 0
        for d_info in decoded_docs:
            if d_info.get("bytes") or d_info.get("file_path"):
                ole_specs.append(
                    EmbeddedDocumentSpec(
                        sheet_name=sh_title,
                        filename=d_info["name"],
                        data=d_info.get("bytes") or b"",
                        file_path=d_info.get("file_path"),
                        start_row_0=obj_start_row - 1,  # 0-based (row 29 -> 28)
                        start_col_0=2,                  # 0-based (col C -> 2)
                        slot_index=slot_idx,
                        max_per_row=5,
                    )
                )
                slot_idx += 1

        ws_f.merge_cells(f"B{hint_row}:E{hint_row}")
        ws_f[f"B{hint_row}"] = (
            "Arquivos anexados no Concilia AI já vêm embutidos acima (clique 2x no ícone para abrir). "
            f"No Excel, ao inserir um Objeto manualmente (Inserir > Objeto), selecione SIM em 'OBJETO ANEXADO' ou informe o nome/link em C{doc_row}. "
            "Sem documento, preencha as OBSERVAÇÕES."
        )
        ws_f[f"B{hint_row}"].font = Font(name="Calibri", size=9, italic=True, color="64748B")
        ws_f[f"B{hint_row}"].alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        ws_f.row_dimensions[hint_row].height = 26

        ws_f.merge_cells(f"B{obs_start_row}:B{obs_end_row}")
        ws_f[f"B{obs_start_row}"] = "OBSERVAÇÕES:"
        ws_f[f"B{obs_start_row}"].font = font_bold
        ws_f[f"B{obs_start_row}"].alignment = Alignment(horizontal="left", vertical="top")
        ws_f.merge_cells(f"C{obs_start_row}:E{obs_end_row}")
        ws_f[f"C{obs_start_row}"] = str(f.get("observations") or "").strip() or None
        ws_f[f"C{obs_start_row}"].font = font_regular
        ws_f[f"C{obs_start_row}"].alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
        for r_o in range(obs_start_row, obs_end_row + 1):
            ws_f[f"B{r_o}"].fill = fill_slate
            ws_f[f"B{r_o}"].border = thin_border
            for col_x in ("C", "D", "E"):
                ws_f[f"{col_x}{r_o}"].border = thin_border
                ws_f[f"{col_x}{r_o}"].fill = fill_input

        ws_f.column_dimensions["A"].width = 4
        ws_f.column_dimensions["B"].width = 22
        ws_f.column_dimensions["C"].width = 46
        ws_f.column_dimensions["D"].width = 20
        ws_f.column_dimensions["E"].width = 20

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    wb.save(output_path)

    # Embed real Microsoft Excel OLE Package Objects (square icons, double-clickable)
    if ole_specs:
        embed_ole_objects_in_xlsx(output_path, ole_specs)

    return output_path
