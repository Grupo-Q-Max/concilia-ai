"""
CONCILIA AI - Q-MAX Balance Sheet Parser
Parses balance sheets exported from Q-MAX accounting software (.xls, .xlsx).
Extracts analytical accounts from Groups 1 (Ativo) and 2 (Passivo & PL)
to generate individual reconciliation cards (Fichas de Conciliação).
"""
import re
import os
from decimal import Decimal, InvalidOperation
from typing import Dict, Any, List, Optional, Tuple
from pathlib import Path
import openpyxl

try:
    import xlrd
except ImportError:
    xlrd = None

try:
    import pandas as pd
except ImportError:
    pd = None

def parse_currency(val: Any) -> Decimal:
    """Converts diverse string/float numbers to exact Decimal."""
    if val is None or val == "":
        return Decimal("0.00")
    if isinstance(val, (int, float)):
        return Decimal(str(round(val, 2)))
    if isinstance(val, Decimal):
        return val

    s = str(val).strip()
    is_neg = False
    if s.startswith("-") or s.endswith("-"):
        is_neg = True
        s = s.replace("-", "").strip()
    if s.upper().endswith("D"):
        # Devedor -> Positivo
        s = s[:-1].strip()
    elif s.upper().endswith("C"):
        # Credor -> Negativo
        is_neg = True
        s = s[:-1].strip()

    s = s.replace("R$", "").replace(" ", "")
    if "," in s and "." in s:
        # Padrão brasileiro: 1.234,56
        s = s.replace(".", "").replace(",", ".")
    elif "," in s and "." not in s:
        s = s.replace(",", ".")

    try:
        dec = Decimal(s)
        return -abs(dec) if is_neg else dec
    except InvalidOperation:
        return Decimal("0.00")

def is_analytical_account(classification: str) -> bool:
    """
    Checks if a classification represents an analytical account.
    In Q-MAX, analytical accounts have maximum depth:
    e.g. X.X.X.XX.XXXXXX (6 digits in the last segment).
    """
    if not classification:
        return False
    clean = str(classification).strip()
    parts = clean.split(".")
    if len(parts) >= 4 and len(parts[-1]) >= 5:
        return True
    # Match regex like 1.1.1.02.000003 or 2.1.5.01.000006
    if re.search(r"\.\d{5,6}$", clean):
        return True
    return False

def parse_qmax_balance_sheet(file_path: str) -> Dict[str, Any]:
    """
    Parses a Q-MAX balance sheet spreadsheet (.xls or .xlsx).
    """
    ext = Path(file_path).suffix.lower()
    raw_rows: List[List[Any]] = []

    if ext == ".xlsx":
        wb = openpyxl.load_workbook(file_path, data_only=True, read_only=True)
        ws = wb.active
        for row in ws.iter_rows(values_only=True):
            raw_rows.append(list(row))
        wb.close()
    elif ext == ".xls":
        if xlrd is not None:
            wb = xlrd.open_workbook(file_path, formatting_info=False)
            ws = wb.sheet_by_index(0)
            for r in range(ws.nrows):
                raw_rows.append(ws.row_values(r))
        else:
            # Fallback to pandas
            df = pd.read_excel(file_path, header=None)
            raw_rows = df.values.tolist()
    else:
        # CSV or others
        import csv
        with open(file_path, "r", encoding="utf-8-sig", errors="replace") as f:
            reader = csv.reader(f)
            for r in reader:
                raw_rows.append(r)

    # 1. Extração do Cabeçalho (Linhas 1 a 4)
    company_name = ""
    cnpj = ""
    period = ""

    for idx in range(min(7, len(raw_rows))):
        row = raw_rows[idx]
        row_str = " ".join(str(cell or "") for cell in row).strip()

        # Procura CNPJ
        cnpj_m = re.search(r"\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b", row_str)
        if cnpj_m and not cnpj:
            cnpj = cnpj_m.group(0)

        # Procura Período
        period_m = re.search(r"\b\d{2}/\d{2}/\d{4}\s*-\s*\d{2}/\d{2}/\d{4}\b", row_str)
        if period_m and not period:
            period = period_m.group(0)

        # Linha 1 ou 2 geralmente tem o nome da empresa
        if len(row) > 1 and row[1]:
            val = str(row[1]).strip()
            if val and not company_name and "EMPRESA" not in val.upper() and len(val) > 3 and not cnpj_m and not period_m:
                company_name = val

    if not company_name:
        for idx in range(min(5, len(raw_rows))):
            for cell in raw_rows[idx]:
                s = str(cell or "").strip()
                if s and len(s) > 5 and not re.search(r"\d{2}/\d{2}/\d{4}", s) and not re.search(r"\d{2}\.\d{3}\.\d{3}", s):
                    company_name = s
                    break
            if company_name:
                break

    # 2. Localização da Tabela de Contas
    # Padrão Q-MAX: Linha 8 é o cabeçalho (0-indexed 7).
    # Colunas: A=Código, B=Classificação, D=Descrição, G=Saldo Anterior, I=Débito, K=Crédito, M=Saldo Atual
    start_row = 8
    for idx, row in enumerate(raw_rows[:15]):
        line_txt = " ".join(str(c or "").upper() for c in row)
        if "CLASSIFICAÇÃO" in line_txt or "CLASSIFICACAO" in line_txt or ("CÓDIGO" in line_txt and "DESCRIÇÃO" in line_txt):
            start_row = idx + 1
            break

    all_table_rows = []
    analytical_accounts = []
    total_active = Decimal("0.00")
    total_passive = Decimal("0.00")

    for r_idx in range(start_row, len(raw_rows)):
        row = raw_rows[r_idx]
        if not row:
            continue

        row_str = " ".join(str(c or "") for c in row).strip()

        # Condição de parada (Resumo do Balancete ou Rodapé)
        if "RESUMO DO BALANCETE" in row_str.upper() or "SISTEMA LICENCIADO" in row_str.upper() or "TOTAL GERAL" in row_str.upper():
            break

        # Extrai por posição com fallback tolerante a colunas vazias
        # A=Código, B=Classificação, D=Descrição, G=Saldo Ant, I=Débito, K=Crédito, M=Saldo Atual
        non_empty = [c for c in row if c is not None and str(c).strip() != ""]
        if len(non_empty) < 2:
            continue

        code_raw = str(row[0] or "").strip() if len(row) > 0 else ""
        class_raw = str(row[1] or "").strip() if len(row) > 1 else ""
        desc_raw = str(row[3] or "").strip() if len(row) > 3 else ""

        # Se coluna D estiver vazia, tenta colunas vizinhas (C ou E)
        if not desc_raw:
            for d_col in [2, 4, 3]:
                if len(row) > d_col and str(row[d_col] or "").strip():
                    desc_raw = str(row[d_col]).strip()
                    break

        # Valores
        # G (idx 6) = Saldo Anterior, I (idx 8) = Débito, K (idx 10) = Crédito, M (idx 12) = Saldo Atual
        initial_val = parse_currency(row[6]) if len(row) > 6 else Decimal("0.00")
        debit_val = parse_currency(row[8]) if len(row) > 8 else Decimal("0.00")
        credit_val = parse_currency(row[10]) if len(row) > 10 else Decimal("0.00")
        current_val = parse_currency(row[12]) if len(row) > 12 else Decimal("0.00")

        # Se as colunas vazias intermediárias foram removidas na importação:
        if current_val == Decimal("0.00") and len(non_empty) >= 5:
            # Mapeia pelos índices de células com conteúdo
            class_cand = ""
            for item in non_empty:
                s = str(item).strip()
                if re.match(r"^\d(\.\d+)+", s):
                    class_cand = s
                    break
            if class_cand:
                class_raw = class_cand

        if not class_raw or not re.match(r"^[1-5]\.", class_raw):
            continue

        is_ana = is_analytical_account(class_raw)
        group = class_raw[0]  # '1'=Ativo, '2'=Passivo/PL

        item_row = {
            "code": code_raw or class_raw.replace(".", ""),
            "classification": class_raw,
            "description": desc_raw,
            "initial_balance": str(initial_val),
            "debit": str(debit_val),
            "credit": str(credit_val),
            "current_balance": str(current_val),
            "is_analytical": is_ana,
            "group": group,
            "nature": "D" if current_val >= Decimal("0.00") else "C"
        }
        all_table_rows.append(item_row)

        # Contabiliza totais dos grupos analíticos 1 e 2
        if is_ana and group == "1":
            total_active += current_val
        elif is_ana and group == "2":
            total_passive += current_val

        # Apenas contas analíticas dos grupos 1 e 2 geram Fichas de Conciliação
        if is_ana and group in ("1", "2"):
            analytical_accounts.append({
                "account_id": f"{code_raw}_{class_raw}",
                "code": code_raw,
                "classification": class_raw,
                "description": desc_raw,
                "group_name": "ATIVO" if group == "1" else "PASSIVO & PL",
                "current_balance": str(current_val),
                "initial_balance": str(initial_val),
                "debit": str(debit_val),
                "credit": str(credit_val),
                "is_zero_movement": (debit_val == Decimal("0.00") and credit_val == Decimal("0.00") and current_val == Decimal("0.00")),
                "nature": "D" if current_val >= Decimal("0.00") else "C"
            })

    diff_integrity = abs(total_active) - abs(total_passive)
    is_balanced = abs(diff_integrity) < Decimal("0.05")

    return {
        "company_name": company_name or "EMPRESA CONTÁBIL",
        "cnpj": cnpj or "00.000.000/0001-00",
        "period": period or "Exercício Atual",
        "total_rows": len(all_table_rows),
        "analytical_count": len(analytical_accounts),
        "all_rows": all_table_rows,
        "analytical_accounts": analytical_accounts,
        "totals": {
            "total_active": str(total_active),
            "total_passive": str(total_passive),
            "difference": str(diff_integrity),
            "is_balanced": is_balanced
        }
    }
