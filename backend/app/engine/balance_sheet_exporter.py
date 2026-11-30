"""
CONCILIA AI - Balance Sheet Reconciliation Excel Exporter
Generates professional multi-sheet Excel workbooks with live Excel formulas
for the complete "Mapa de Conciliação Contábil por Balancete".
"""
import os
import re
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from decimal import Decimal
from typing import Dict, Any, List

def sanitize_sheet_name(raw_name: str, used_names: set) -> str:
    """Sanitizes sheet name to comply with Excel limits (<= 31 chars, no invalid chars, unique)."""
    clean = re.sub(r'[:\\/?*\[\]]', '_', str(raw_name)).strip()
    if not clean:
        clean = "Ficha"
    base = clean[:28]
    candidate = base
    counter = 1
    while candidate.upper() in used_names:
        candidate = f"{base[:25]}_{counter}"
        counter += 1
    used_names.add(candidate.upper())
    return candidate

def export_balance_sheet_map_to_excel(
    project_data: Dict[str, Any],
    output_path: str
) -> str:
    """
    Builds a complete, professional Excel workbook with:
    1. Capa & Informações Gerais
    2. Índice / Painel de Fechamento
    3. Balancete Completo com colunas VERIFICAR e DOCS
    4. Uma aba para cada Ficha de Conciliação com fórmulas vivas
    5. Ocorrências de Fechamento
    """
    wb = openpyxl.Workbook()
    # Remove default sheet
    wb.remove(wb.active)

    # Styles
    navy = "1B365D"
    sky = "0284C7"
    emerald = "059669"
    rose = "E11D48"
    amber = "D97706"
    slate_header = "F1F5F9"

    font_title = Font(name="Calibri", size=14, bold=True, color="1B365D")
    font_bold = Font(name="Calibri", size=11, bold=True)
    font_header = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    font_regular = Font(name="Calibri", size=10)
    font_small = Font(name="Calibri", size=9, color="64748B")
    font_status_ok = Font(name="Calibri", size=11, bold=True, color="059669")
    font_status_warn = Font(name="Calibri", size=11, bold=True, color="D97706")
    font_status_err = Font(name="Calibri", size=11, bold=True, color="E11D48")

    fill_navy = PatternFill(start_color=navy, end_color=navy, fill_type="solid")
    fill_sub = PatternFill(start_color="334155", end_color="334155", fill_type="solid")
    fill_ok = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
    fill_err = PatternFill(start_color="FFE4E6", end_color="FFE4E6", fill_type="solid")
    fill_warn = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
    fill_slate = PatternFill(start_color=slate_header, end_color=slate_header, fill_type="solid")

    thin_border = Border(
        left=Side(style='thin', color='CBD5E1'),
        right=Side(style='thin', color='CBD5E1'),
        top=Side(style='thin', color='CBD5E1'),
        bottom=Side(style='thin', color='CBD5E1')
    )
    double_bottom_border = Border(
        left=Side(style='thin', color='CBD5E1'),
        right=Side(style='thin', color='CBD5E1'),
        top=Side(style='thin', color='CBD5E1'),
        bottom=Side(style='double', color='1B365D')
    )

    meta = project_data.get("metadata", {})
    company = meta.get("company_name", "EMPRESA")
    cnpj = meta.get("cnpj", "")
    period = meta.get("period", "")
    fichas = project_data.get("fichas", [])
    balancete_rows = project_data.get("balancete_rows", [])
    used_sheet_names = set()

    # =========================================================================
    # 1. ABA CAPA & INFORMAÇÕES GERAIS
    # =========================================================================
    ws_capa = wb.create_sheet(title=sanitize_sheet_name("Capa", used_sheet_names))
    ws_capa.views.sheetView[0].showGridLines = True

    ws_capa["B2"] = "MAPA DE CONCILIAÇÃO CONTÁBIL"
    ws_capa["B2"].font = font_title
    ws_capa["B3"] = f"{company} • Período: {period}"
    ws_capa["B3"].font = font_small

    info_fields = [
        ("Empresa / Razão Social:", company),
        ("CNPJ:", cnpj),
        ("Período de Referência:", period),
        ("Responsável pela Conciliação:", meta.get("preparer_name", "")),
        ("Data da Conciliação:", meta.get("preparer_date", "")),
        ("Revisor Contábil:", meta.get("reviewer_name", "")),
        ("Data da Revisão:", meta.get("reviewer_date", "")),
        ("Sistema Contábil:", meta.get("accounting_software", "Q-MAX")),
        ("Status Geral do Fechamento:", meta.get("closing_status", "EM ANDAMENTO"))
    ]

    r_curr = 5
    for label, val in info_fields:
        ws_capa[f"B{r_curr}"] = label
        ws_capa[f"B{r_curr}"].font = font_bold
        ws_capa[f"D{r_curr}"] = val
        ws_capa[f"D{r_curr}"].font = font_regular
        r_curr += 1

    ws_capa.column_dimensions["B"].width = 30
    ws_capa.column_dimensions["C"].width = 5
    ws_capa.column_dimensions["D"].width = 45

    # =========================================================================
    # 2. ABA ÍNDICE / PAINEL GERAL
    # =========================================================================
    ws_index = wb.create_sheet(title=sanitize_sheet_name("Índice de Fichas", used_sheet_names))
    ws_index.views.sheetView[0].showGridLines = True

    ws_index["B2"] = "PAINEL DE FICHAS DE CONCILIAÇÃO"
    ws_index["B2"].font = font_title
    ws_index["B3"] = f"{company} • Total de Fichas Analíticas: {len(fichas)}"
    ws_index["B3"].font = font_small

    headers_index = ["Código", "Classificação", "Descrição da Conta", "Saldo Balancete (R$)", "D/C", "Diferença Conciliação", "Documento Suporte", "Status"]
    for col_i, h in enumerate(headers_index, start=2):
        cell = ws_index.cell(row=5, column=col_i, value=h)
        cell.font = font_header
        cell.fill = fill_navy
        cell.alignment = Alignment(horizontal="center" if col_i in (2, 6, 8, 9) else "left", vertical="center")

    ficha_sheet_map = {}
    r_idx = 6
    for f in fichas:
        c_code = f.get("code", "")
        c_class = f.get("classification", "")
        c_desc = f.get("description", "")
        bal_num = float(f.get("current_balance", 0))
        status_f = f.get("status", "PENDÊNCIA DE CONCILIAÇÃO")
        doc_status = f.get("document_status", "SEM DOCUMENTO")
        diff_f = float(f.get("difference", 0))

        sh_name = sanitize_sheet_name(f"{c_code}_{c_class}", used_sheet_names)
        ficha_sheet_map[c_code] = sh_name

        ws_index.cell(row=r_idx, column=2, value=c_code).alignment = Alignment(horizontal="center")
        ws_index.cell(row=r_idx, column=3, value=c_class)
        ws_index.cell(row=r_idx, column=4, value=c_desc)

        c_bal = ws_index.cell(row=r_idx, column=5, value=abs(bal_num))
        c_bal.number_format = '#,##0.00'
        c_bal.alignment = Alignment(horizontal="right")

        ws_index.cell(row=r_idx, column=6, value="D" if bal_num >= 0 else "C").alignment = Alignment(horizontal="center")

        c_dif = ws_index.cell(row=r_idx, column=7, value=diff_f)
        c_dif.number_format = '#,##0.00'
        c_dif.alignment = Alignment(horizontal="right")

        ws_index.cell(row=r_idx, column=8, value=doc_status).alignment = Alignment(horizontal="center")
        st_cell = ws_index.cell(row=r_idx, column=9, value=status_f)
        st_cell.alignment = Alignment(horizontal="center")

        if "CONCILIADA" in status_f and "SEM" not in status_f:
            st_cell.fill = fill_ok
            st_cell.font = font_status_ok
        elif "SEM DOCUMENTO" in status_f:
            st_cell.fill = fill_warn
            st_cell.font = font_status_warn
        else:
            st_cell.fill = fill_err
            st_cell.font = font_status_err

        for col_i in range(2, 10):
            ws_index.cell(row=r_idx, column=col_i).border = thin_border
            if col_i != 9:
                ws_index.cell(row=r_idx, column=col_i).font = font_regular

        r_idx += 1

    ws_index.column_dimensions["B"].width = 12
    ws_index.column_dimensions["C"].width = 20
    ws_index.column_dimensions["D"].width = 40
    ws_index.column_dimensions["E"].width = 22
    ws_index.column_dimensions["F"].width = 8
    ws_index.column_dimensions["G"].width = 22
    ws_index.column_dimensions["H"].width = 22
    ws_index.column_dimensions["I"].width = 30

    # =========================================================================
    # 3. ABA BALANCETE COMPLETO (COM COLUNAS 'VERIFICAR' E 'DOCS')
    # =========================================================================
    ws_bal = wb.create_sheet(title=sanitize_sheet_name("Balancete", used_sheet_names))
    ws_bal.views.sheetView[0].showGridLines = True

    ws_bal["B2"] = "BALANCETE DE VERIFICAÇÃO CONTÁBIL"
    ws_bal["B2"].font = font_title
    ws_bal["B3"] = f"{company} • CNPJ: {cnpj} • Período: {period}"
    ws_bal["B3"].font = font_small

    headers_bal = ["Código", "Classificação", "Descrição da Conta", "Saldo Anterior", "Débito", "Crédito", "Saldo Atual", "D/C", "VERIFICAR", "DOCS"]
    for col_i, h in enumerate(headers_bal, start=2):
        cell = ws_bal.cell(row=5, column=col_i, value=h)
        cell.font = font_header
        cell.fill = fill_navy
        cell.alignment = Alignment(horizontal="center" if col_i in (2, 9, 10, 11) else "left", vertical="center")

    fichas_by_code = {f.get("code"): f for f in fichas}

    r_bal = 6
    for b in balancete_rows:
        code_b = b.get("code", "")
        class_b = b.get("classification", "")
        desc_b = b.get("description", "")
        cur_b = float(b.get("current_balance", 0))
        is_ana = b.get("is_analytical", False)

        ws_bal.cell(row=r_bal, column=2, value=code_b).alignment = Alignment(horizontal="center")
        ws_bal.cell(row=r_bal, column=3, value=class_b)
        ws_bal.cell(row=r_bal, column=4, value=desc_b)

        c_init = ws_bal.cell(row=r_bal, column=5, value=float(b.get("initial_balance", 0)))
        c_init.number_format = '#,##0.00'
        c_deb = ws_bal.cell(row=r_bal, column=6, value=float(b.get("debit", 0)))
        c_deb.number_format = '#,##0.00'
        c_cred = ws_bal.cell(row=r_bal, column=7, value=float(b.get("credit", 0)))
        c_cred.number_format = '#,##0.00'
        c_cur = ws_bal.cell(row=r_bal, column=8, value=abs(cur_b))
        c_cur.number_format = '#,##0.00'

        ws_bal.cell(row=r_bal, column=9, value="D" if cur_b >= 0 else "C").alignment = Alignment(horizontal="center")

        # Colunas VERIFICAR e DOCS
        v_cell = ws_bal.cell(row=r_bal, column=10)
        d_cell = ws_bal.cell(row=r_bal, column=11)
        v_cell.alignment = Alignment(horizontal="center")
        d_cell.alignment = Alignment(horizontal="center")

        if not is_ana or not (class_b.startswith("1.") or class_b.startswith("2.")):
            v_cell.value = "-"
            d_cell.value = "-"
        else:
            f_match = fichas_by_code.get(code_b)
            if not f_match:
                v_cell.value = "SEM FICHA"
                v_cell.fill = fill_slate
                v_cell.font = font_bold
                d_cell.value = "0"
            else:
                st = f_match.get("status", "")
                docs_count = len(f_match.get("documents", []))
                d_cell.value = str(docs_count)
                is_dispensed = f_match.get("dispensed", False)

                if is_dispensed:
                    v_cell.value = "DISPENSADA"
                    v_cell.fill = fill_slate
                    v_cell.font = font_status_ok
                elif "CONCILIADA" in st and "SEM" not in st and docs_count > 0:
                    v_cell.value = "OK"
                    v_cell.fill = fill_ok
                    v_cell.font = font_status_ok
                elif docs_count == 0 and float(f_match.get("difference", 0)) == 0:
                    v_cell.value = "SEM DOCUMENTO"
                    v_cell.fill = fill_warn
                    v_cell.font = font_status_warn
                elif float(f_match.get("difference", 0)) != 0 and docs_count > 0:
                    v_cell.value = f"VALOR DIVERGENTE (R$ {float(f_match.get('difference', 0)):.2f})"
                    v_cell.fill = fill_err
                    v_cell.font = font_status_err
                else:
                    v_cell.value = "DIVERGENTE + SEM DOC"
                    v_cell.fill = fill_err
                    v_cell.font = font_status_err

        for col_i in range(2, 12):
            ws_bal.cell(row=r_bal, column=col_i).border = thin_border
            if col_i not in (10,):
                ws_bal.cell(row=r_bal, column=col_i).font = font_regular

        r_bal += 1

    ws_bal.column_dimensions["B"].width = 12
    ws_bal.column_dimensions["C"].width = 18
    ws_bal.column_dimensions["D"].width = 38
    ws_bal.column_dimensions["E"].width = 16
    ws_bal.column_dimensions["F"].width = 16
    ws_bal.column_dimensions["G"].width = 16
    ws_bal.column_dimensions["H"].width = 16
    ws_bal.column_dimensions["I"].width = 6
    ws_bal.column_dimensions["J"].width = 28
    ws_bal.column_dimensions["K"].width = 10

    # =========================================================================
    # 4. ABAS INDIVIDUAIS DAS FICHAS DE CONCILIAÇÃO (COM FÓRMULAS VIVAS)
    # =========================================================================
    for f in fichas:
        c_code = f.get("code", "")
        sh_title = ficha_sheet_map.get(c_code, sanitize_sheet_name(c_code, used_sheet_names))
        ws_f = wb.create_sheet(title=sh_title)
        ws_f.views.sheetView[0].showGridLines = True

        c_class = f.get("classification", "")
        c_desc = f.get("description", "Valor Incorreto")
        bal_num = float(f.get("current_balance", 0))

        # Cabeçalho da Ficha
        ws_f["B2"] = "FICHA DE CONCILIAÇÃO CONTÁBIL"
        ws_f["B2"].font = font_title
        ws_f["B3"] = f"{company} • Período Base: {period}"
        ws_f["B3"].font = font_small

        ws_f["B5"] = "Classificação Contábil:"
        ws_f["B5"].font = font_bold
        ws_f["C5"] = c_class
        ws_f["C5"].font = font_bold

        ws_f["D5"] = "Código Reduzido:"
        ws_f["D5"].font = font_bold
        ws_f["E5"] = c_code
        ws_f["E5"].font = font_bold

        ws_f["B6"] = "Nome da Conta:"
        ws_f["B6"].font = font_bold
        ws_f["C6"] = c_desc
        ws_f["C6"].font = font_bold

        ws_f["B7"] = "Responsável / Data:"
        ws_f["C7"] = f"{meta.get('preparer_name', '')} ({meta.get('preparer_date', '')})"
        ws_f["D7"] = "Revisor / Data:"
        ws_f["E7"] = f"{meta.get('reviewer_name', '')} ({meta.get('reviewer_date', '')})"

        # Status da Ficha com Fórmula Viva
        ws_f["B9"] = "STATUS DA CONCILIAÇÃO:"
        ws_f["B9"].font = font_bold
        # A fórmula do status avalia se a linha da conferência de débito e crédito é 0
        ws_f["C9"] = '=IF(AND(ROUND(C21,2)=0, ROUND(D21,2)=0), "CONTA CONCILIADA", "PENDÊNCIA DE CONCILIAÇÃO")'
        ws_f["C9"].font = font_bold
        ws_f["C9"].fill = fill_slate

        # Tabela de Lançamentos
        headers_tbl = ["DATA", "HISTÓRICO DO LANÇAMENTO", "DÉBITO (R$)", "CRÉDITO (R$)"]
        for col_i, h in enumerate(headers_tbl, start=2):
            cell = ws_f.cell(row=11, column=col_i, value=h)
            cell.font = font_header
            cell.fill = fill_navy
            cell.alignment = Alignment(horizontal="center" if col_i in (2, 4, 5) else "left", vertical="center")

        # Linha 1 fixa: SALDO CONFORME DOC. SUPORTE
        ws_f["B12"] = period.split("-")[-1].strip() if "-" in period else "31/12/2025"
        ws_f["B12"].alignment = Alignment(horizontal="center")
        ws_f["C12"] = "SALDO CONFORME DOC. SUPORTE"

        items = f.get("items", [])
        init_item = items[0] if items else {}
        deb_init = float(init_item.get("debit", 0)) if init_item else (abs(bal_num) if bal_num >= 0 else 0)
        cred_init = float(init_item.get("credit", 0)) if init_item else (abs(bal_num) if bal_num < 0 else 0)

        c12_d = ws_f["D12"]
        c12_d.value = deb_init
        c12_d.number_format = '#,##0.00'
        c12_c = ws_f["E12"]
        c12_c.value = cred_init
        c12_c.number_format = '#,##0.00'

        # Linhas adicionais editáveis (13 a 17)
        for r_item in range(13, 18):
            item_data = items[r_item - 12] if len(items) > (r_item - 12) else {}
            ws_f[f"B{r_item}"] = item_data.get("date", "")
            ws_f[f"B{r_item}"].alignment = Alignment(horizontal="center")
            ws_f[f"C{r_item}"] = item_data.get("history", "")
            d_val = ws_f[f"D{r_item}"]
            d_val.value = float(item_data.get("debit", 0)) if item_data else 0
            d_val.number_format = '#,##0.00'
            c_val = ws_f[f"E{r_item}"]
            c_val.value = float(item_data.get("credit", 0)) if item_data else 0
            c_val.number_format = '#,##0.00'
            for col_x in ("B", "C", "D", "E"):
                ws_f[f"{col_x}{r_item}"].border = thin_border
                ws_f[f"{col_x}{r_item}"].font = font_regular

        for col_x in ("B", "C", "D", "E"):
            ws_f[f"{col_x}12"].border = thin_border
            ws_f[f"{col_x}12"].font = font_regular

        # Linha SOMA (Linha 18): =SUM(D12:D17) e =SUM(E12:E17)
        ws_f["B18"] = ""
        ws_f["C18"] = "SOMA DOS LANÇAMENTOS"
        ws_f["C18"].font = font_bold
        ws_f["D18"] = "=SUM(D12:D17)"
        ws_f["D18"].font = font_bold
        ws_f["D18"].number_format = '#,##0.00'
        ws_f["E18"] = "=SUM(E12:E17)"
        ws_f["E18"].font = font_bold
        ws_f["E18"].number_format = '#,##0.00'
        for col_x in ("B", "C", "D", "E"):
            ws_f[f"{col_x}18"].border = thin_border
            ws_f[f"{col_x}18"].fill = fill_slate

        # Linha SALDO DA CONCILIAÇÃO (Linha 19): Se Débito > Crédito, Débito = Dif, senão Crédito = Dif
        ws_f["C19"] = "SALDO DA CONCILIAÇÃO"
        ws_f["C19"].font = font_bold
        ws_f["D19"] = "=IF(D18>E18, D18-E18, 0)"
        ws_f["D19"].font = font_bold
        ws_f["D19"].number_format = '#,##0.00'
        ws_f["E19"] = "=IF(E18>D18, E18-D18, 0)"
        ws_f["E19"].font = font_bold
        ws_f["E19"].number_format = '#,##0.00'
        for col_x in ("B", "C", "D", "E"):
            ws_f[f"{col_x}19"].border = thin_border

        # Linha SALDO DO BALANCETE (Linha 20): Saldo contábil oficial
        ws_f["C20"] = "SALDO DO BALANCETE"
        ws_f["C20"].font = font_bold
        ws_f["D20"] = abs(bal_num) if bal_num >= 0 else 0
        ws_f["D20"].font = font_bold
        ws_f["D20"].number_format = '#,##0.00'
        ws_f["E20"] = abs(bal_num) if bal_num < 0 else 0
        ws_f["E20"].font = font_bold
        ws_f["E20"].number_format = '#,##0.00'
        for col_x in ("B", "C", "D", "E"):
            ws_f[f"{col_x}20"].border = thin_border
            ws_f[f"{col_x}20"].fill = fill_slate

        # Linha CONFERÊNCIA [FICHA - BALANCETE] (Linha 21): =ROUND(D19-D20, 2) e =ROUND(E19-E20, 2)
        ws_f["C21"] = "CONFERÊNCIA [FICHA] − [BALANCETE]"
        ws_f["C21"].font = font_bold
        ws_f["D21"] = "=ROUND(D19-D20, 2)"
        ws_f["D21"].font = font_bold
        ws_f["D21"].number_format = '#,##0.00'
        ws_f["E21"] = "=ROUND(E19-E20, 2)"
        ws_f["E21"].font = font_bold
        ws_f["E21"].number_format = '#,##0.00'
        for col_x in ("B", "C", "D", "E"):
            ws_f[f"{col_x}21"].border = double_bottom_border

        # Seção de Documentos Suporte Anexados
        ws_f["B23"] = "DOCUMENTOS SUPORTE ANEXADOS:"
        ws_f["B23"].font = font_bold
        docs = f.get("documents", [])
        if docs:
            for d_idx, doc in enumerate(docs, start=24):
                ws_f[f"C{d_idx}"] = f"📎 {doc.get('name', 'Comprovante')} ({doc.get('size_str', '')}) - {doc.get('date', '')}"
                ws_f[f"C{d_idx}"].font = font_small
        else:
            ws_f["C24"] = "⚠️ Nenhum documento anexado." if not f.get("dispensed") else f"Dispensada: {f.get('justification', 'Sem saldo e sem movimento')}"
            ws_f["C24"].font = font_status_warn if not f.get("dispensed") else font_small

        ws_f.column_dimensions["B"].width = 16
        ws_f.column_dimensions["C"].width = 44
        ws_f.column_dimensions["D"].width = 22
        ws_f.column_dimensions["E"].width = 22

    # Salva o arquivo final
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    wb.save(output_path)
    return output_path
