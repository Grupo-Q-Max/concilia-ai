"""
CONCILIA AI - Q-MAX Balance Sheet Parser
Parses balance sheets exported from Q-MAX accounting software (.xls, .xlsx, .csv).
Extracts metadata (Company, CNPJ, Period) and analytical accounts from Groups 1 (Ativo)
and 2 (Passivo & PL) to generate individual reconciliation sheets (Fichas de Conciliação).
"""
import re
import os
import csv
from decimal import Decimal, InvalidOperation
from typing import Dict, Any, List, Optional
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


def _clean_code(val: Any) -> str:
    """Normalizes account code (converts float 536.0 from xlrd into '536')."""
    if val is None:
        return ""
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    s = str(val).strip()
    if re.match(r"^\d+\.0$", s):
        return s[:-2]
    return s


def is_analytical_account(classification: str) -> bool:
    """
    Checks if a classification represents an analytical account.
    In Q-MAX, analytical accounts have maximum depth:
    e.g. X.X.X.XX.XXXXXX (5-6 digits in the last segment).
    """
    if not classification:
        return False
    clean = str(classification).strip()
    parts = clean.split(".")
    if len(parts) >= 4 and len(parts[-1]) >= 5:
        return True
    if re.search(r"\.\d{5,6}$", clean):
        return True
    return False


def _detect_column_indices(header_row: List[Any]) -> Dict[str, int]:
    """
    Detects column indices from the table header row, falling back to
    the standard Q-MAX layout: A=0(Código), B=1(Classificação), D=3(Descrição),
    G=6(Saldo Anterior), I=8(Débito), K=10(Crédito), M=12(Saldo Atual).
    """
    detected: Dict[str, int] = {}
    for idx, cell in enumerate(header_row):
        txt = str(cell or "").strip().upper()
        if not txt:
            continue
        if ("CÓD" in txt or "COD" in txt) and "code" not in detected:
            detected["code"] = idx
        elif ("CLASSIF" in txt or txt == "CONTA") and "classification" not in detected:
            detected["classification"] = idx
        elif ("DESCRI" in txt or "NOME" in txt or "CONTA" in txt) and "description" not in detected and idx != detected.get("classification"):
            detected["description"] = idx
        elif "ANTERIOR" in txt and "initial" not in detected:
            detected["initial"] = idx
        elif ("DÉBITO" in txt or "DEBITO" in txt) and "debit" not in detected:
            detected["debit"] = idx
        elif ("CRÉDITO" in txt or "CREDITO" in txt) and "credit" not in detected:
            detected["credit"] = idx
        elif ("ATUAL" in txt or "FINAL" in txt) and "current" not in detected:
            detected["current"] = idx

    return {
        "code": detected.get("code", 0),
        "classification": detected.get("classification", 1),
        "description": detected.get("description", 3),
        "initial": detected.get("initial", 6),
        "debit": detected.get("debit", 8),
        "credit": detected.get("credit", 10),
        "current": detected.get("current", 12),
    }


def _read_xls_rows(file_path: str) -> List[List[Any]]:
    """
    Reads the first sheet of an .xls file. Some Q-MAX exports have wrong sheet
    offsets in the BOUNDSHEET record ("Expected BOF record"); in that case we
    locate the worksheet BOF records manually and retry.
    """
    try:
        wb = xlrd.open_workbook(file_path, formatting_info=False)
        ws = wb.sheet_by_index(0)
        return [ws.row_values(r) for r in range(ws.nrows)]
    except Exception:
        wb = xlrd.open_workbook(file_path, on_demand=True, ignore_workbook_corruption=True)
        mem = wb.mem
        # BOF (0x0809) with substream type 0x0010 = worksheet
        positions = []
        i = mem.find(b"\x09\x08")
        while i != -1:
            if len(mem) >= i + 8 and mem[i + 6:i + 8] == b"\x10\x00":
                positions.append(i)
            i = mem.find(b"\x09\x08", i + 1)
        # Skip the first BOF if it is the workbook globals (type 0x0005)
        if not positions:
            raise
        wb._sh_abs_posn = positions[: wb.nsheets]
        ws = wb.sheet_by_index(0)
        return [ws.row_values(r) for r in range(ws.nrows)]


def parse_qmax_balance_sheet(file_path: str) -> Dict[str, Any]:
    """
    Parses a Q-MAX balance sheet spreadsheet (.xls, .xlsx, or .csv).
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
            raw_rows = _read_xls_rows(file_path)
        else:
            df = pd.read_excel(file_path, header=None)
            raw_rows = df.values.tolist()
    else:
        with open(file_path, "r", encoding="utf-8-sig", errors="replace") as f:
            reader = csv.reader(f)
            for r in reader:
                raw_rows.append(r)

    # 1. Extração do Cabeçalho (Linhas 1 a 7)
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

        # Procura Período (ex: 01/01/2025 - 31/12/2025 ou 01/01/2025 a 31/12/2025)
        period_m = re.search(r"\b\d{2}/\d{2}/\d{4}\s*(?:-|a|A|até|ATÉ)\s*\d{2}/\d{2}/\d{4}\b", row_str)
        if period_m and not period:
            period = period_m.group(0)

        # Razão Social geralmente está em B1 (ou primeira célula textual limpa)
        for col_try in (1, 0, 2):
            if len(row) > col_try and row[col_try]:
                val = str(row[col_try]).strip()
                upper_v = val.upper()
                if (
                    val
                    and not company_name
                    and len(val) > 3
                    and not upper_v.startswith(("EMPRESA:", "CNPJ", "PERÍODO", "PERIODO", "BALANCETE", "PÁGINA", "PAGINA", "DATA"))
                    and not re.search(r"\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}", val)
                    and not re.search(r"\d{2}/\d{2}/\d{4}", val)
                ):
                    company_name = val
                    break

    if not company_name:
        for idx in range(min(5, len(raw_rows))):
            for cell in raw_rows[idx]:
                s = str(cell or "").strip()
                if s and len(s) > 5 and not re.search(r"\d{2}/\d{2}/\d{4}", s) and not re.search(r"\d{2}\.\d{3}\.\d{3}", s):
                    company_name = s
                    break
            if company_name:
                break

    # 2. Localização da Tabela de Contas e Colunas
    header_idx = 7
    start_row = 8
    for idx, row in enumerate(raw_rows[:18]):
        line_txt = " ".join(str(c or "").upper() for c in row)
        if "CLASSIFICAÇÃO" in line_txt or "CLASSIFICACAO" in line_txt or ("CÓDIGO" in line_txt and "DESCRIÇÃO" in line_txt) or ("CODIGO" in line_txt and "DESCRICAO" in line_txt):
            header_idx = idx
            start_row = idx + 1
            break

    col_map = _detect_column_indices(raw_rows[header_idx]) if header_idx < len(raw_rows) else {
        "code": 0, "classification": 1, "description": 3, "initial": 6, "debit": 8, "credit": 10, "current": 12
    }

    all_accounts: List[Dict[str, Any]] = []
    analytical_accounts: List[Dict[str, Any]] = []
    total_active = Decimal("0.00")
    total_passive = Decimal("0.00")
    asset_ana_count = 0
    liab_ana_count = 0

    for r_idx in range(start_row, len(raw_rows)):
        row = raw_rows[r_idx]
        if not row:
            continue

        row_str = " ".join(str(c or "") for c in row).strip()
        upper_row = row_str.upper()

        # Condição de parada (Resumo do Balancete ou Rodapé)
        if "RESUMO DO BALANCETE" in upper_row or "SISTEMA LICENCIADO" in upper_row or "TOTAL GERAL" in upper_row:
            break

        non_empty = [c for c in row if c is not None and str(c).strip() != ""]
        if len(non_empty) < 2:
            continue

        code_raw = _clean_code(row[col_map["code"]]) if len(row) > col_map["code"] else ""
        class_raw = str(row[col_map["classification"]] or "").strip() if len(row) > col_map["classification"] else ""
        desc_raw = str(row[col_map["description"]] or "").strip() if len(row) > col_map["description"] else ""

        # Fallback caso descrição esteja em coluna vizinha
        if not desc_raw:
            for d_col in (2, 3, 4):
                if d_col != col_map["classification"] and d_col != col_map["code"] and len(row) > d_col:
                    cand = str(row[d_col] or "").strip()
                    if cand:
                        desc_raw = cand
                        break

        initial_val = parse_currency(row[col_map["initial"]]) if len(row) > col_map["initial"] else Decimal("0.00")
        debit_val = parse_currency(row[col_map["debit"]]) if len(row) > col_map["debit"] else Decimal("0.00")
        credit_val = parse_currency(row[col_map["credit"]]) if len(row) > col_map["credit"] else Decimal("0.00")
        current_val = parse_currency(row[col_map["current"]]) if len(row) > col_map["current"] else Decimal("0.00")

        # Limpeza de espaços extras e quebras na descrição
        desc_clean = re.sub(r"\s+", " ", desc_raw).strip()

        if not class_raw or not re.match(r"^[1-5](\.|$)", class_raw):
            continue

        is_ana = is_analytical_account(class_raw)
        group_int = int(class_raw[0])
        indicator = "D" if current_val >= Decimal("0.00") else "C"
        unique_code = code_raw or class_raw.replace(".", "")

        account_obj = {
            "code": unique_code,
            "classification": class_raw,
            "description": desc_clean,
            "initial_balance": float(initial_val),
            "debit": float(debit_val),
            "credit": float(credit_val),
            "final_balance": float(current_val),
            "current_balance": float(current_val),
            "indicator": indicator,
            "nature": indicator,
            "is_analytical": is_ana,
            "group": group_int,
            "group_name": "ATIVO" if group_int == 1 else ("PASSIVO & PL" if group_int == 2 else f"GRUPO {group_int}"),
            "is_zero_movement": (debit_val == Decimal("0.00") and credit_val == Decimal("0.00") and current_val == Decimal("0.00")),
        }
        all_accounts.append(account_obj)

        if is_ana and group_int == 1:
            total_active += current_val
            asset_ana_count += 1
            analytical_accounts.append(account_obj)
        elif is_ana and group_int == 2:
            total_passive += current_val
            liab_ana_count += 1
            analytical_accounts.append(account_obj)

    diff_integrity = abs(total_active) - abs(total_passive)
    is_balanced = abs(diff_integrity) < Decimal("0.05")

    clean_company = company_name or "EMPRESA CONTÁBIL"
    clean_cnpj = cnpj or ""
    clean_period = period or ""

    return {
        "metadata": {
            "company_name": clean_company,
            "cnpj": clean_cnpj,
            "period": clean_period,
        },
        "accounts": all_accounts,
        "analytical_accounts": analytical_accounts,
        "summary": {
            "total_accounts": len(all_accounts),
            "analytical_count": len(analytical_accounts),
            "asset_analytical_count": asset_ana_count,
            "liability_analytical_count": liab_ana_count,
            "total_asset_final": float(total_active),
            "total_liability_final": float(total_passive),
            "is_balanced": is_balanced,
        },
        # Backward-compatible fields
        "company_name": clean_company,
        "cnpj": clean_cnpj,
        "period": clean_period,
        "total_rows": len(all_accounts),
        "analytical_count": len(analytical_accounts),
        "all_rows": all_accounts,
        "totals": {
            "total_active": str(total_active),
            "total_passive": str(total_passive),
            "difference": str(diff_integrity),
            "is_balanced": is_balanced,
        },
    }
