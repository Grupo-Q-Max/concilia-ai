"""
CONCILIA AI - Q-MAX & Universal Brazilian Balance Sheet Parser
Parses balance sheets exported from Q-MAX and other Brazilian accounting ERPs
(.xls, .xlsx, .xlsm, .csv, HTML/XML-disguised .xls).
Extracts metadata (Company, CNPJ, Period) and analytical accounts from Groups 1
(Ativo) and 2 (Passivo & PL) to generate individual reconciliation sheets.
"""
import csv
import io
import math
import re
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import openpyxl

try:
    import xlrd
except ImportError:
    xlrd = None

try:
    import pandas as pd
except ImportError:
    pd = None


# Matches dotted accounting classifications like:
# 1, 1.1, 1.1.1.01.000001, 1.1.1.01.0001, 1.1.01.001, 01.01.01.0001
_DOTTED_CLASS_RE = re.compile(r"^0?[1-9](?:\.\d+)*$")
_DOTTED_CHILD_RE = re.compile(r"^0?[1-5](?:\.\d+)+$")


def parse_currency(val: Any) -> Decimal:
    """Converts diverse Brazilian/international string or float numbers to exact Decimal."""
    if val is None or val == "":
        return Decimal("0.00")
    if isinstance(val, bool):
        return Decimal("0.00")
    if isinstance(val, int):
        return Decimal(val)
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            return Decimal("0.00")
        return Decimal(str(round(val, 2)))
    if isinstance(val, Decimal):
        return Decimal("0.00") if val.is_nan() or val.is_infinite() else val

    s = str(val).replace("\xa0", " ").strip()
    if not s or s.lower() in ("nan", "none", "-", "--", "—"):
        return Decimal("0.00")

    is_neg = False
    if s.startswith("(") and s.endswith(")"):
        is_neg = True
        s = s[1:-1].strip()
    if s.startswith("-") or s.endswith("-"):
        is_neg = True
        s = s.replace("-", "").strip()

    upper_s = s.upper()
    if re.search(r"(?:^|\s|\d)D[B]?$", upper_s) and not upper_s.endswith("USD"):
        # Devedor -> Positivo
        s = re.sub(r"\s*D[B]?$", "", s, flags=re.IGNORECASE).strip()
    elif re.search(r"(?:^|\s|\d)C[R]?$", upper_s):
        # Credor -> Negativo
        is_neg = True
        s = re.sub(r"\s*C[R]?$", "", s, flags=re.IGNORECASE).strip()

    s = s.replace("R$", "").replace("$", "").replace(" ", "")
    if not s:
        return Decimal("0.00")

    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            # Padrão brasileiro: 1.234,56
            s = s.replace(".", "").replace(",", ".")
        else:
            # Padrão internacional: 1,234.56
            s = s.replace(",", "")
    elif "," in s:
        # 1234,56 -> 1234.56
        s = s.replace(",", ".")
    elif s.count(".") > 1:
        # Ex: 1.234.567 (separador de milhar sem decimais)
        s = s.replace(".", "")

    try:
        dec = Decimal(s)
        return -abs(dec) if is_neg else dec
    except InvalidOperation:
        return Decimal("0.00")


def _looks_like_currency(val: Any) -> bool:
    """Returns True if `val` looks like a numeric monetary value (not a classification or text)."""
    if val is None or isinstance(val, bool):
        return False
    if isinstance(val, (int, float, Decimal)):
        if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
            return False
        return True
    s = str(val).replace("\xa0", " ").strip()
    if not s:
        return False
    # Reject dotted classifications like 1.1.1.01 (no comma) or dates like 31/12/2025
    if "/" in s:
        return False
    if "," not in s and re.match(r"^\d+\.\d+\.\d+", s):
        return False
    cleaned = re.sub(r"R\$|\$|\s|\(|\)|[DCdc][BbRr]?$", "", s).strip()
    if cleaned.endswith("-"):
        cleaned = "-" + cleaned[:-1]
    if not cleaned:
        return False
    return bool(re.match(r"^[+-]?\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,4})?$|^[+-]?\d+(?:[.,]\d{1,4})?$", cleaned))


def _clean_code(val: Any) -> str:
    """Normalizes account code (converts float 536.0 from xlrd into '536')."""
    if val is None or isinstance(val, bool):
        return ""
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            return ""
        if val.is_integer():
            return str(int(val))
    s = str(val).replace("\xa0", " ").strip()
    if re.match(r"^\d+\.0$", s):
        return s[:-2]
    return s


def _normalize_classification(val: Any) -> str:
    """Normalizes a classification cell value cleanly."""
    if val is None or isinstance(val, bool):
        return ""
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            return ""
        if val.is_integer():
            return str(int(val))
        return str(val).strip()
    s = str(val).replace("\xa0", " ").strip()
    # Remove spaces around dots (e.g. "1 . 1 . 01")
    s = re.sub(r"\s*\.\s*", ".", s)
    # Remove trailing dot if any ("1.1.1.")
    s = s.rstrip(".")
    return s


def _extract_group_number(classification: str) -> Optional[int]:
    """Extracts leading accounting group (1..9), handling leading zeros like '01.01.01'."""
    if not classification:
        return None
    first_seg = classification.split(".")[0]
    if not first_seg.isdigit():
        return None
    g = int(first_seg)
    return g if 1 <= g <= 9 else None


def is_analytical_account(classification: str) -> bool:
    """
    Checks if a classification represents an analytical account by Q-MAX convention:
    e.g. X.X.X.XX.XXXXXX (5-6 digits in the last segment).
    Note: Inside `parse_qmax_balance_sheet`, structural tree leaf detection also
    supports shorter masks (e.g. 2, 3, or 4 digits in the last segment).
    """
    if not classification:
        return False
    clean = _normalize_classification(classification)
    parts = clean.split(".")
    if len(parts) >= 4 and len(parts[-1]) >= 5:
        return True
    if re.search(r"\.\d{5,6}$", clean):
        return True
    return False


def _detect_column_indices(header_row: List[Any], next_row: Optional[List[Any]] = None) -> Tuple[Dict[str, int], bool]:
    """
    Detects column indices from the table header row (and optional second sub-header row).
    Returns (detected_map_only_found_keys, used_next_row).
    """
    def scan_row(row: List[Any], target: Dict[str, int]) -> int:
        hits = 0
        for idx, cell in enumerate(row):
            txt = str(cell or "").replace("\xa0", " ").strip().upper()
            if not txt:
                continue
            if ("CÓD" in txt or "COD" in txt or "REDUZ" in txt) and "code" not in target:
                target["code"] = idx
                hits += 1
            elif ("CLASSIF" in txt or "ESTRUTURAL" in txt or txt in ("CONTA", "CONTA CONTÁBIL", "CONTA CONTABIL")) and "classification" not in target:
                target["classification"] = idx
                hits += 1
            elif ("DESCRI" in txt or "NOME" in txt or "TÍTULO" in txt or "TITULO" in txt or "HISTÓR" in txt or "CONTA" in txt) and "description" not in target and idx != target.get("classification"):
                target["description"] = idx
                hits += 1
            elif ("ANTERIOR" in txt or "INICIAL" in txt or "ANT." in txt) and "initial" not in target:
                target["initial"] = idx
                hits += 1
            elif ("DÉBITO" in txt or "DEBITO" in txt or txt in ("DEB", "DEB.", "DÉB", "DÉB.")) and "debit" not in target:
                target["debit"] = idx
                hits += 1
            elif ("CRÉDITO" in txt or "CREDITO" in txt or txt in ("CRED", "CRED.", "CRÉD", "CRÉD.")) and "credit" not in target:
                target["credit"] = idx
                hits += 1
            elif ("ATUAL" in txt or "FINAL" in txt or "FECHAMENTO" in txt) and "current" not in target:
                target["current"] = idx
                hits += 1
        return hits

    detected: Dict[str, int] = {}
    scan_row(header_row, detected)

    used_next = False
    if next_row:
        # Check if next_row is a continuation of a 2-row header (no dotted classification)
        next_has_class = any(_DOTTED_CHILD_RE.match(_normalize_classification(c)) for c in next_row)
        if not next_has_class:
            before = set(detected.keys())
            scan_row(next_row, detected)
            if set(detected.keys()) != before:
                used_next = True

    return detected, used_next


def _is_header_row(row: List[Any]) -> bool:
    """Determines whether a row looks like a balance sheet table header."""
    line_txt = " ".join(str(c or "").replace("\xa0", " ").upper() for c in row)
    if not line_txt.strip():
        return False
    if "CLASSIFICAÇÃO" in line_txt or "CLASSIFICACAO" in line_txt or "ESTRUTURAL" in line_txt:
        return True
    has_acct = any(k in line_txt for k in ("CÓDIGO", "CODIGO", "CÓD", "COD.", "CONTA", "REDUZ"))
    has_desc = any(k in line_txt for k in ("DESCRIÇÃO", "DESCRICAO", "DESCRI", "NOME", "TÍTULO", "TITULO"))
    has_bal = any(k in line_txt for k in ("SALDO", "ANTERIOR", "DÉBITO", "DEBITO", "CRÉDITO", "CREDITO", "ATUAL", "FINAL"))
    return (has_acct and has_desc) or (has_acct and has_bal) or (has_desc and has_bal)


def _score_sheet_rows(rows: List[List[Any]]) -> int:
    """Scores a sheet by how many balance-sheet-like dotted classification rows it contains."""
    score = 0
    for row in rows[:400]:
        for cell in row[:6]:
            c = _normalize_classification(cell)
            if _DOTTED_CHILD_RE.match(c):
                score += 1
                break
    return score


def _read_xls_all_sheets(file_path: str) -> List[Tuple[str, List[List[Any]]]]:
    """
    Reads all sheets of an .xls file. Some Q-MAX exports have wrong sheet
    offsets in the BOUNDSHEET record ("Expected BOF record"); in that case we
    locate the worksheet BOF records manually and retry.
    """
    try:
        wb = xlrd.open_workbook(file_path, formatting_info=False)
        return [
            (wb.sheet_by_index(i).name, [wb.sheet_by_index(i).row_values(r) for r in range(wb.sheet_by_index(i).nrows)])
            for i in range(wb.nsheets)
        ]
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
        if not positions:
            raise
        wb._sh_abs_posn = positions[: wb.nsheets]
        sheets = []
        for idx_s in range(min(wb.nsheets, len(positions))):
            ws = wb.sheet_by_index(idx_s)
            sheets.append((ws.name, [ws.row_values(r) for r in range(ws.nrows)]))
        return sheets


def _read_spreadsheet_rows(file_path: str) -> List[List[Any]]:
    """
    Universally loads the best balance sheet worksheet from .xlsx, .xls, .xlsm,
    .csv, HTML-disguised .xls, or XML SpreadsheetML files.
    """
    ext = Path(file_path).suffix.lower()
    sheets: List[Tuple[str, List[List[Any]]]] = []

    def try_openpyxl() -> List[Tuple[str, List[List[Any]]]]:
        wb = openpyxl.load_workbook(file_path, data_only=True, read_only=True)
        out = []
        try:
            for name in wb.sheetnames:
                ws = wb[name]
                rows = [list(r) for r in ws.iter_rows(values_only=True)]
                out.append((name, rows))
        finally:
            wb.close()
        return out

    def try_calamine() -> List[Tuple[str, List[List[Any]]]]:
        if pd is None:
            return []
        all_dfs = pd.read_excel(file_path, engine="calamine", sheet_name=None, header=None)
        return [(str(name), df.values.tolist()) for name, df in all_dfs.items()]

    def try_html() -> List[Tuple[str, List[List[Any]]]]:
        if pd is None:
            return []
        dfs = pd.read_html(file_path, header=None)
        return [(f"html_{i}", df.values.tolist()) for i, df in enumerate(dfs)]

    def try_xml_spreadsheetml() -> List[Tuple[str, List[List[Any]]]]:
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
        if "<Workbook" not in content or "<Table" not in content:
            return []
        tree = ET.fromstring(content)
        rows = []
        ns = {"ss": "urn:schemas-microsoft-com:office:spreadsheet"}
        for row in tree.findall(".//ss:Row", ns) or tree.findall(".//{urn:schemas-microsoft-com:office:spreadsheet}Row"):
            r_vals = []
            for cell in row.findall(".//ss:Cell", ns) or row.findall(".//{urn:schemas-microsoft-com:office:spreadsheet}Cell"):
                data = cell.find(".//ss:Data", ns) or cell.find(".//{urn:schemas-microsoft-com:office:spreadsheet}Data")
                r_vals.append(data.text if data is not None else "")
            rows.append(r_vals)
        return [("xml", rows)] if rows else []

    def try_csv() -> List[Tuple[str, List[List[Any]]]]:
        for enc in ("utf-8-sig", "cp1252", "latin-1", "utf-16"):
            try:
                with open(file_path, "r", encoding=enc, errors="strict") as f:
                    sample = f.read(8192)
                best_sep = max([";", ",", "\t", "|"], key=lambda sep: sample.count(sep))
                with open(file_path, "r", encoding=enc, errors="replace") as f:
                    rows = list(csv.reader(f, delimiter=best_sep))
                if rows and max(len(r) for r in rows[:30]) >= 3:
                    return [("csv", rows)]
            except Exception:
                continue
        return []

    readers = []
    if ext in (".xlsx", ".xlsm"):
        readers = [try_openpyxl, try_calamine]
        if xlrd is not None:
            readers.append(lambda: _read_xls_all_sheets(file_path))
        readers.extend([try_html, try_xml_spreadsheetml, try_csv])
    elif ext == ".xls":
        if xlrd is not None:
            readers.append(lambda: _read_xls_all_sheets(file_path))
        readers.extend([try_calamine, try_openpyxl, try_html, try_xml_spreadsheetml, try_csv])
    else:
        readers = [try_csv, try_openpyxl, try_calamine, try_html, try_xml_spreadsheetml]

    last_err: Optional[Exception] = None
    for reader_fn in readers:
        try:
            cand = reader_fn()
            if cand and any(rows for _, rows in cand):
                sheets = cand
                break
        except Exception as exc:
            last_err = exc
            continue

    if not sheets:
        if last_err:
            raise last_err
        return []

    if len(sheets) == 1:
        return sheets[0][1]

    # Prefer sheet with highest balance-sheet classification score (tie-break: sheet name containing 'balancete')
    best_sheet = max(
        sheets,
        key=lambda item: (
            _score_sheet_rows(item[1]),
            1 if "balancete" in item[0].lower() else 0,
            len(item[1]),
        ),
    )
    return best_sheet[1]


def _calibrate_columns_from_data(
    raw_rows: List[List[Any]],
    start_row: int,
    detected: Dict[str, int],
) -> Tuple[Dict[str, int], Dict[str, Optional[int]]]:
    """
    Verifies header-detected columns against actual data rows and heals any
    misalignment (merged headers, compact tables without spacer columns,
    swapped Code/Classification columns, or separate D/C indicator columns).
    Returns (col_map, dc_col_map).
    """
    sample_rows = raw_rows[start_row:start_row + 120]
    max_cols = max((len(r) for r in sample_rows), default=0)

    # 1. Count dotted classifications per column
    class_hits: Dict[int, int] = {}
    for r in sample_rows:
        for idx, cell in enumerate(r):
            c = _normalize_classification(cell)
            if _DOTTED_CHILD_RE.match(c):
                class_hits[idx] = class_hits.get(idx, 0) + 1

    # Choose classification column: trust detected only if it actually has hits; otherwise pick best data column
    class_col = detected.get("classification")
    if class_col is None or class_hits.get(class_col, 0) == 0:
        if class_hits:
            class_col = max(class_hits, key=lambda k: class_hits[k])
        else:
            class_col = detected.get("classification", 1)

    # Collect rows that actually have a valid classification in `class_col`
    acct_rows = [
        r for r in sample_rows
        if len(r) > class_col and _DOTTED_CLASS_RE.match(_normalize_classification(r[class_col]))
        and (_extract_group_number(_normalize_classification(r[class_col])) or 99) <= 5
    ]

    # 2. Code column: must NOT equal class_col
    code_col = detected.get("code")
    if code_col == class_col:
        code_col = None
    if code_col is None:
        # Look for an integer-like column before or right after class_col
        best_code_col = None
        best_code_hits = 0
        for col_i in range(min(4, max_cols)):
            if col_i == class_col:
                continue
            hits = sum(
                1 for r in acct_rows
                if len(r) > col_i and re.match(r"^\d{1,10}$", _clean_code(r[col_i]))
            )
            if hits > best_code_hits:
                best_code_hits = hits
                best_code_col = col_i
        code_col = best_code_col if best_code_col is not None else (0 if class_col != 0 else -1)

    # 3. Analyze every remaining column across acct_rows: numeric count, D/C count, text length
    num_counts: Dict[int, int] = {}
    nonzero_counts: Dict[int, int] = {}
    dc_counts: Dict[int, int] = {}
    text_lengths: Dict[int, List[int]] = {}

    for r in acct_rows:
        for col_i, cell in enumerate(r):
            if col_i in (class_col, code_col):
                continue
            if cell is None or str(cell).replace("\xa0", " ").strip() == "":
                continue
            s = str(cell).replace("\xa0", " ").strip()
            if s.upper() in ("D", "C", "DB", "CR"):
                dc_counts[col_i] = dc_counts.get(col_i, 0) + 1
            elif _looks_like_currency(cell):
                num_counts[col_i] = num_counts.get(col_i, 0) + 1
                if parse_currency(cell) != Decimal("0.00"):
                    nonzero_counts[col_i] = nonzero_counts.get(col_i, 0) + 1
            else:
                text_lengths.setdefault(col_i, []).append(len(s))

    # 4. Description column: trust detected if it has real text, else pick best text column
    desc_col = detected.get("description")
    if desc_col in (class_col, code_col) or not text_lengths.get(desc_col or -1):
        if text_lengths:
            desc_col = max(
                text_lengths,
                key=lambda k: (len(text_lengths[k]), sum(text_lengths[k]) / max(1, len(text_lengths[k]))),
            )
        else:
            desc_col = detected.get("description", 3)

    # 5. Snap / detect monetary columns (initial, debit, credit, current)
    min_num_hits = max(1, len(acct_rows) // 6)
    real_num_cols = sorted(
        col_i for col_i, cnt in num_counts.items()
        if cnt >= min_num_hits and col_i > (desc_col if desc_col is not None else -1)
    )
    # Fallback: allow any numeric column not equal to code/class/desc
    if not real_num_cols:
        real_num_cols = sorted(
            col_i for col_i, cnt in num_counts.items()
            if cnt >= 1 and col_i not in (code_col, class_col, desc_col)
        )

    def snap_numeric(role: str) -> Optional[int]:
        col = detected.get(role)
        if col is None:
            return None
        if num_counts.get(col, 0) >= min_num_hits:
            return col
        # Handle merged header cells where header text sits 1 col left or right of numbers
        for delta in (1, -1, 2):
            cand = col + delta
            if cand in real_num_cols and cand not in (code_col, class_col, desc_col):
                return cand
        return None

    initial_col = snap_numeric("initial")
    debit_col = snap_numeric("debit")
    credit_col = snap_numeric("credit")
    current_col = snap_numeric("current")

    # If any core monetary columns weren't snapped cleanly (or collided), map from ordered `real_num_cols`
    snapped = [c for c in (initial_col, debit_col, credit_col, current_col) if c is not None]
    has_collision = len(snapped) != len(set(snapped))
    if current_col is None or has_collision:
        if len(real_num_cols) >= 4:
            # Take last 4 numeric columns (standard: Saldo Anterior, Débito, Crédito, Saldo Atual)
            initial_col, debit_col, credit_col, current_col = real_num_cols[-4:]
        elif len(real_num_cols) == 3:
            initial_col = None
            debit_col, credit_col, current_col = real_num_cols
        elif len(real_num_cols) == 2:
            initial_col = real_num_cols[0]
            debit_col = None
            credit_col = None
            current_col = real_num_cols[1]
        elif len(real_num_cols) == 1:
            initial_col = None
            debit_col = None
            credit_col = None
            current_col = real_num_cols[0]

    # Final fallback to classic Q-MAX layout only if no numeric columns were discovered at all
    col_map = {
        "code": code_col if code_col is not None else 0,
        "classification": class_col if class_col is not None else 1,
        "description": desc_col if desc_col is not None else 3,
        "initial": initial_col if initial_col is not None else (6 if not real_num_cols else -1),
        "debit": debit_col if debit_col is not None else (8 if not real_num_cols else -1),
        "credit": credit_col if credit_col is not None else (10 if not real_num_cols else -1),
        "current": current_col if current_col is not None else (12 if not real_num_cols else -1),
    }

    # 6. Detect separate adjacent D/C indicator columns (e.g. col M = valor, col N = 'D'/'C')
    min_dc_hits = max(1, len(acct_rows) // 5)
    dc_cols: Dict[str, Optional[int]] = {"initial": None, "current": None}
    for role in ("initial", "current"):
        c_idx = col_map[role]
        if c_idx is not None and c_idx >= 0:
            if dc_counts.get(c_idx + 1, 0) >= min_dc_hits:
                dc_cols[role] = c_idx + 1

    return col_map, dc_cols


def _apply_dc_indicator(val: Decimal, dc_cell: Any) -> Decimal:
    """Applies a separate D/C indicator column when value does not already carry a sign."""
    if val == Decimal("0.00") or dc_cell is None:
        return val
    dc = str(dc_cell).replace("\xa0", " ").strip().upper()
    if dc in ("C", "CR", "CRED", "CREDOR"):
        return -abs(val)
    if dc in ("D", "DB", "DEB", "DEVEDOR"):
        return abs(val)
    return val


def parse_qmax_balance_sheet(file_path: str) -> Dict[str, Any]:
    """
    Parses a Q-MAX or standard Brazilian accounting balance sheet spreadsheet
    (.xls, .xlsx, .xlsm, .csv, HTML/XML-disguised .xls).
    """
    raw_rows = _read_spreadsheet_rows(file_path)

    # 1. Extração do Cabeçalho (primeiras linhas)
    company_name = ""
    cnpj = ""
    period = ""

    for idx in range(min(12, len(raw_rows))):
        row = raw_rows[idx]
        row_str = " ".join(str(cell or "") for cell in row).replace("\xa0", " ").strip()

        # Procura CNPJ
        cnpj_m = re.search(r"\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b", row_str)
        if cnpj_m and not cnpj:
            cnpj = cnpj_m.group(0)

        # Procura Período (ex: 01/01/2025 - 31/12/2025 ou 01/01/2025 a 31/12/2025)
        period_m = re.search(r"\b\d{2}/\d{2}/\d{4}\s*(?:-|–|—|a|A|até|ATÉ)\s*\d{2}/\d{2}/\d{4}\b", row_str)
        if period_m and not period:
            period = period_m.group(0)

        # Razão Social geralmente está em B1 / A1 (ou após "Empresa:")
        if not company_name:
            emp_m = re.search(r"EMPRESA\s*:\s*([^\n|]+)", row_str, flags=re.IGNORECASE)
            if emp_m:
                cand_emp = re.sub(r"\s+CNPJ.*$", "", emp_m.group(1), flags=re.IGNORECASE).strip(" -:")
                if len(cand_emp) > 3:
                    company_name = cand_emp

        if not company_name:
            for col_try in (1, 0, 2, 3):
                if len(row) > col_try and row[col_try]:
                    val = str(row[col_try]).replace("\xa0", " ").strip()
                    upper_v = val.upper()
                    if (
                        val
                        and len(val) > 3
                        and not upper_v.startswith((
                            "EMPRESA:", "CNPJ", "PERÍODO", "PERIODO", "BALANCETE",
                            "PÁGINA", "PAGINA", "DATA", "HORA", "SISTEMA", "EMISSÃO", "EMISSAO",
                            "CÓDIGO", "CODIGO", "CLASSIF", "CONTA",
                        ))
                        and not re.search(r"\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}", val)
                        and not re.search(r"\d{2}/\d{2}/\d{4}", val)
                        and not _DOTTED_CLASS_RE.match(_normalize_classification(val))
                    ):
                        company_name = val
                        break

    if not company_name:
        for idx in range(min(6, len(raw_rows))):
            for cell in raw_rows[idx]:
                s = str(cell or "").replace("\xa0", " ").strip()
                if (
                    s
                    and len(s) > 5
                    and not re.search(r"\d{2}/\d{2}/\d{4}", s)
                    and not re.search(r"\d{2}\.\d{3}\.\d{3}", s)
                    and not s.upper().startswith(("BALANCETE", "CÓDIGO", "CODIGO", "CLASSIF"))
                ):
                    company_name = s
                    break
            if company_name:
                break

    # 2. Localização da Tabela de Contas e Calibração Inteligente de Colunas
    header_idx = -1
    start_row = 0
    for idx, row in enumerate(raw_rows[:40]):
        if _is_header_row(row):
            header_idx = idx
            start_row = idx + 1
            break

    detected_cols: Dict[str, int] = {}
    if header_idx >= 0 and header_idx < len(raw_rows):
        next_r = raw_rows[header_idx + 1] if (header_idx + 1) < len(raw_rows) else None
        detected_cols, used_next = _detect_column_indices(raw_rows[header_idx], next_r)
        if used_next:
            start_row = header_idx + 2
    else:
        # No header row found — find first row with a dotted classification
        for idx, row in enumerate(raw_rows[:50]):
            if any(_DOTTED_CHILD_RE.match(_normalize_classification(c)) for c in row[:6]):
                start_row = idx
                break

    col_map, dc_cols = _calibrate_columns_from_data(raw_rows, start_row, detected_cols)

    # 3. Leitura das Linhas de Contas
    all_accounts: List[Dict[str, Any]] = []

    for r_idx in range(start_row, len(raw_rows)):
        row = raw_rows[r_idx]
        if not row:
            continue

        row_str = " ".join(str(c or "") for c in row).replace("\xa0", " ").strip()
        upper_row = row_str.upper()

        # Ignora rodapés/cabeçalhos repetidos de página sem interromper o balancete
        if "SISTEMA LICENCIADO" in upper_row or _is_header_row(row):
            continue

        # Condição de parada: Resumo do Balancete ou Total Geral (somente após já ter lido contas)
        if all_accounts and ("RESUMO DO BALANCETE" in upper_row or "TOTAL GERAL" in upper_row):
            break

        non_empty = [c for c in row if c is not None and str(c).replace("\xa0", " ").strip() != ""]
        if len(non_empty) < 2:
            continue

        c_col = col_map["classification"]
        code_col = col_map["code"]
        desc_col = col_map["description"]

        code_raw = _clean_code(row[code_col]) if (code_col >= 0 and len(row) > code_col) else ""
        class_raw = _normalize_classification(row[c_col]) if (c_col >= 0 and len(row) > c_col) else ""
        desc_raw = str(row[desc_col] or "").replace("\xa0", " ").strip() if (desc_col >= 0 and len(row) > desc_col) else ""

        # Fallback: se a classificação não está na coluna principal, tenta células vizinhas iniciais
        if not class_raw or not _DOTTED_CLASS_RE.match(class_raw):
            for try_col in range(min(4, len(row))):
                cand_cls = _normalize_classification(row[try_col])
                if _DOTTED_CHILD_RE.match(cand_cls):
                    class_raw = cand_cls
                    if try_col == code_col:
                        code_raw = ""
                    break

        group_int = _extract_group_number(class_raw)
        if not class_raw or not _DOTTED_CLASS_RE.match(class_raw) or group_int is None or group_int > 5:
            continue

        # Fallback caso descrição esteja em coluna vizinha
        if not desc_raw:
            for d_col in range(min(6, len(row))):
                if d_col in (c_col, code_col):
                    continue
                cand = str(row[d_col] or "").replace("\xa0", " ").strip()
                if cand and not _looks_like_currency(cand) and not _DOTTED_CLASS_RE.match(_normalize_classification(cand)):
                    desc_raw = cand
                    break

        def read_money(role: str) -> Decimal:
            idx_m = col_map[role]
            if idx_m < 0 or len(row) <= idx_m:
                return Decimal("0.00")
            val = parse_currency(row[idx_m])
            dc_idx = dc_cols.get(role)
            if dc_idx is not None and len(row) > dc_idx:
                val = _apply_dc_indicator(val, row[dc_idx])
            return val

        initial_val = read_money("initial")
        debit_val = read_money("debit")
        credit_val = read_money("credit")
        current_val = read_money("current")

        desc_clean = re.sub(r"\s+", " ", desc_raw).strip()
        indicator = "D" if current_val >= Decimal("0.00") else "C"
        unique_code = code_raw or class_raw.replace(".", "")

        all_accounts.append({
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
            "is_analytical": False,  # Resolved structurally below
            "group": group_int,
            "group_name": "ATIVO" if group_int == 1 else ("PASSIVO & PL" if group_int == 2 else f"GRUPO {group_int}"),
            "is_zero_movement": (debit_val == Decimal("0.00") and credit_val == Decimal("0.00") and current_val == Decimal("0.00")),
            "_has_explicit_code": bool(code_raw),
        })

    # 4. Detecção Estrutural de Contas Analíticas (compatível com QUALQUER máscara de plano de contas!)
    # Uma conta é sintética se outra conta do balancete começa com "<classificacao>."
    all_classes = [a["classification"] for a in all_accounts]
    parent_classes = set()
    for cls in all_classes:
        parts = cls.split(".")
        for k in range(1, len(parts)):
            parent_classes.add(".".join(parts[:k]))

    # Verifica se existem contas no padrão estrito Q-MAX (5-6 dígitos no último nível) nos grupos 1/2
    strict_g12_matches = [
        a for a in all_accounts
        if a["group"] in (1, 2)
        and a["classification"] not in parent_classes
        and is_analytical_account(a["classification"])
    ]

    # Profundidade máxima encontrada por grupo
    max_depth_by_group: Dict[int, int] = {}
    for a in all_accounts:
        d = len(a["classification"].split("."))
        g = a["group"]
        if d > max_depth_by_group.get(g, 0):
            max_depth_by_group[g] = d

    use_strict_qmax = len(strict_g12_matches) > 0
    strict_depths = {len(a["classification"].split(".")) for a in strict_g12_matches}

    analytical_accounts: List[Dict[str, Any]] = []
    total_active = Decimal("0.00")
    total_passive = Decimal("0.00")
    asset_ana_count = 0
    liab_ana_count = 0

    for acc in all_accounts:
        cls = acc["classification"]
        parts = cls.split(".")
        depth = len(parts)
        is_parent = cls in parent_classes
        g = acc["group"]
        has_code = acc.pop("_has_explicit_code", False)

        if is_parent:
            is_ana = False
        elif use_strict_qmax:
            # Padrão Q-MAX: aceita contas com 5-6 dígitos no último nível OU folhas na mesma profundidade
            # máxima com código reduzido (caso o plano misture máscaras de 4 e 5-6 dígitos no último nível).
            is_ana = is_analytical_account(cls) or (
                depth in strict_depths and depth >= 4 and has_code
            )
        else:
            # Plano de contas com máscara alternativa (ex: 1.1.1.01.0001, 1.1.01.001, 1.1.1.01.01, 1.1.001)
            g_max_depth = max_depth_by_group.get(g, depth)
            if depth >= 4:
                is_ana = True
            elif depth >= 2 and depth == g_max_depth:
                is_ana = True
            elif depth >= 3 and has_code and round(acc["final_balance"], 2) != 0:
                is_ana = True
            else:
                is_ana = False

        acc["is_analytical"] = is_ana
        cur_dec = Decimal(str(round(acc["final_balance"], 2)))

        if is_ana and g == 1:
            total_active += cur_dec
            asset_ana_count += 1
            analytical_accounts.append(acc)
        elif is_ana and g == 2:
            total_passive += cur_dec
            liab_ana_count += 1
            analytical_accounts.append(acc)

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
