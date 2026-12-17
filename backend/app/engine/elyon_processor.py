"""
CONCILIA AI - ELYON Specialized Bank Statement & Cashflow Processor
Faithful Python port of ELYON's VBA macro `RelatorioConferenciaUnificado`:
- Consolidates `Pagos` (Col F date, H+M+G history prefixed with 'PGTO ', Col J negated)
  and `Recebidos` (Col F date, H+M+G history prefixed with 'RECEBIMENTO ', Col J positive)
  into the `Relatório` table sorted ascending by date.
- Compares daily totals of `Extrato` (Col A date, Col E value) vs `Relatório`
  into the `Conferencia` table (`Diferença = Valor Extrato - Valor Relatório`),
  highlighting divergent dates in red in the exported Excel workbook.

Supports both:
- 1 unified workbook (.xlsm / .xlsx / .xls) containing `Pagos`, `Recebidos` and `Extrato` sheets
- 3 separate files (Pagos, Recebidos, and optional Extrato in Excel/CSV/PDF)
"""
from __future__ import annotations

import csv
import datetime as dt
import math
import re
import unicodedata
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import openpyxl
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

try:
    import xlrd  # type: ignore
except Exception:
    xlrd = None


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _norm_key(text: str) -> str:
    return re.sub(r"\s+", " ", _strip_accents(text)).strip().lower()


def _parse_number(val: Any) -> Optional[Decimal]:
    """Parses Excel numeric cells, Brazilian '1.234,56', or US '1,234.56' strings."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, Decimal):
        if val.is_nan() or val.is_infinite():
            return None
        return val
    if isinstance(val, (int, float)):
        if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
            return None
        return Decimal(str(val))

    s = str(val).replace("\xa0", " ").strip()
    if not s:
        return None
    # Strip currency prefix/suffix
    s = re.sub(r"R\$|\s", "", s, flags=re.IGNORECASE)
    if not s:
        return None

    # Handle trailing D/C or accounting parentheses (1.234,56)
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg = True
        s = s[1:-1]
    if s.startswith("-"):
        neg = not neg
        s = s[1:]
    elif s.startswith("+"):
        s = s[1:]
    if s.endswith("-"):
        neg = not neg
        s = s[:-1]

    if not re.match(r"^[\d.,]+$", s):
        return None

    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        parts = s.split(",")
        if len(parts) == 2 and len(parts[1]) <= 2:
            s = s.replace(",", ".")
        else:
            s = s.replace(",", "")

    try:
        dec = Decimal(s)
        return -dec if neg else dec
    except InvalidOperation:
        return None


def _parse_date(val: Any) -> Optional[dt.date]:
    """Parses datetime/date objects, Excel serial numbers, or dd/mm/yyyy / yyyy-mm-dd strings."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, dt.datetime):
        return val.date()
    if isinstance(val, dt.date):
        return val
    if isinstance(val, (int, float)):
        # Excel serial date sanity range (1990..2100)
        if 32874 <= float(val) <= 73050:
            base = dt.date(1899, 12, 30)
            return base + dt.timedelta(days=int(val))
        return None

    s = str(val).replace("\xa0", " ").strip()
    if not s:
        return None
    # Extract leading date pattern if timestamp follows
    m_br = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{2,4})", s)
    if m_br:
        d, mo, y = int(m_br.group(1)), int(m_br.group(2)), int(m_br.group(3))
        if y < 100:
            y += 2000
        try:
            return dt.date(y, mo, d)
        except ValueError:
            return None

    m_iso = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m_iso:
        y, mo, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        try:
            return dt.date(y, mo, d)
        except ValueError:
            return None

    return None


def _clean_text(val: Any) -> str:
    if val is None:
        return ""
    return re.sub(r"\s+", " ", str(val).replace("\xa0", " ")).strip()


def _sniff_is_html(file_path: str) -> bool:
    """Detects HTML tables disguised as .xls/.xlsx (common in bank/ERP 'Exportar Excel' downloads)."""
    try:
        with open(file_path, "rb") as f:
            head = f.read(2048)
    except OSError:
        return False
    if head.startswith(b"\xef\xbb\xbf"):
        head = head[3:]
    head_l = head.lstrip().lower()
    if head_l.startswith((b"\xd0\xcf\x11\xe0", b"pk\x03\x04")):
        return False
    return head_l.startswith((b"<table", b"<html", b"<!doctype html", b"<meta", b"<head", b"<body", b"<tr", b"<style")) and b"<t" in head_l


def _decode_html_bytes(raw: bytes) -> str:
    m = re.search(rb"charset\s*=\s*['\"]?([A-Za-z0-9_\-]+)", raw[:4096], flags=re.IGNORECASE)
    candidates = []
    if m:
        candidates.append(m.group(1).decode("ascii", "ignore"))
    candidates += ["utf-8-sig", "cp1252", "latin-1"]
    for enc in candidates:
        try:
            return raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("latin-1", errors="replace")


def _read_html_tables(file_path: str) -> Dict[str, List[List[Any]]]:
    """Parses every <table> of an HTML file into rows, expanding colspan so column positions match Excel."""
    from html.parser import HTMLParser

    with open(file_path, "rb") as f:
        text = _decode_html_bytes(f.read())

    class _TableParser(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self.tables: List[List[List[Any]]] = []
            self._depth = 0
            self._row: Optional[List[Any]] = None
            self._cell: Optional[List[str]] = None
            self._colspan = 1

        def handle_starttag(self, tag, attrs):
            tag = tag.lower()
            if tag == "table":
                self._depth += 1
                self.tables.append([])
            elif tag == "tr" and self._depth:
                self._row = []
            elif tag in ("td", "th") and self._row is not None:
                self._cell = []
                span = dict(attrs).get("colspan") or "1"
                try:
                    self._colspan = max(1, min(int(str(span).strip()), 50))
                except ValueError:
                    self._colspan = 1
            elif tag == "br" and self._cell is not None:
                self._cell.append(" ")

        def handle_endtag(self, tag):
            tag = tag.lower()
            if tag in ("td", "th") and self._row is not None and self._cell is not None:
                val = re.sub(r"\s+", " ", "".join(self._cell).replace("\xa0", " ")).strip()
                self._row.append(val if val else None)
                for _ in range(self._colspan - 1):
                    self._row.append(None)
                self._cell = None
                self._colspan = 1
            elif tag == "tr" and self._row is not None:
                if self._cell is not None:
                    self.handle_endtag("td")
                if self.tables:
                    self.tables[-1].append(self._row)
                self._row = None
            elif tag == "table" and self._depth:
                self._depth -= 1

        def handle_data(self, data):
            if self._cell is not None:
                self._cell.append(data)

    parser = _TableParser()
    parser.feed(text)
    parser.close()

    out: Dict[str, List[List[Any]]] = {}
    tables = [t for t in parser.tables if t]
    if not tables:
        return {"Sheet1": []}
    if len(tables) == 1:
        return {"Sheet1": tables[0]}
    # Excel concatenates multiple tables of one HTML page in a single sheet.
    merged: List[List[Any]] = []
    for t in tables:
        merged.extend(t)
    out["Sheet1"] = merged
    return out


def _read_all_sheets(file_path: str) -> Dict[str, List[List[Any]]]:
    """Reads all sheets from .xlsx, .xlsm, .xls, .csv (or HTML disguised as .xls) into a {sheet_name: rows} dict."""
    ext = Path(file_path).suffix.lower()
    if ext in (".xls", ".xlsx", ".xlsm", ".htm", ".html") and _sniff_is_html(file_path):
        return _read_html_tables(file_path)
    if ext in (".xlsx", ".xlsm"):
        # read_only=False evita truncamento em arquivos .xlsx (ex.: Itaú Empresas) que gravam
        # tag <dimension ref="A1:F13"/> incorreta no XML interno da planilha.
        wb = openpyxl.load_workbook(file_path, data_only=True, read_only=False)
        out: Dict[str, List[List[Any]]] = {}
        try:
            for name in wb.sheetnames:
                ws = wb[name]
                out[name] = [list(r) for r in ws.iter_rows(values_only=True)]
        finally:
            wb.close()
        return out

    if ext == ".xls" and xlrd is not None:
        wb = xlrd.open_workbook(file_path, formatting_info=False)
        out = {}
        for idx in range(wb.nsheets):
            ws = wb.sheet_by_index(idx)
            rows = []
            for r in range(ws.nrows):
                row_vals = []
                for c in range(ws.ncols):
                    cell = ws.cell(r, c)
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        try:
                            tup = xlrd.xldate_as_tuple(cell.value, wb.datemode)
                            row_vals.append(dt.date(tup[0], tup[1], tup[2]))
                        except Exception:
                            row_vals.append(cell.value)
                    else:
                        row_vals.append(cell.value)
                rows.append(row_vals)
            out[ws.name] = rows
        return out

    if ext == ".csv":
        for enc in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                with open(file_path, "r", encoding=enc, errors="strict") as f:
                    sample = f.read(8192)
                sep = max([";", ",", "\t"], key=lambda ch: sample.count(ch))
                with open(file_path, "r", encoding=enc, errors="replace") as f:
                    rows = list(csv.reader(f, delimiter=sep))
                return {"Sheet1": rows}
            except Exception:
                continue
        return {"Sheet1": []}

    raise ValueError(f"Formato de arquivo não suportado para ELYON: {ext}")


def _find_sheet_by_keywords(sheets: Dict[str, List[List[Any]]], keywords: Tuple[str, ...]) -> Optional[List[List[Any]]]:
    for name, rows in sheets.items():
        nk = _norm_key(name)
        if any(kw in nk for kw in keywords):
            return rows
    return None


def _extract_pagos_or_recebidos(
    rows: List[List[Any]],
    prefix: str,
    negate_value: bool,
) -> List[Dict[str, Any]]:
    """
    Replicates VBA macro extraction on `Pagos` / `Recebidos`:
      - Col F (idx 5): Data Conciliação / Pagamento
      - Col H (idx 7): Proprietário
      - Col M (idx 12): Conta / Histórico
      - Col G (idx 6): Título
      - Col J (idx 9): Corrigido (Valor)
      - Col N (idx 13): Banco (used for multi-bank filtering)
    Falls back to header-name matching only if standard F/J columns have no data.
    """
    col_date = 5    # F
    col_title = 6   # G
    col_owner = 7   # H
    col_val = 9     # J
    col_acct = 12   # M
    col_bank = 13   # N

    def _detect_bank_col(default_col: int) -> int:
        for hdr_row in rows[:15]:
            norm_cells = [_norm_key(c) for c in hdr_row]
            b_idx = next((i for i, c in enumerate(norm_cells) if c == "banco" or c.startswith("banco ")), None)
            if b_idx is not None:
                return b_idx
        return default_col

    resolved_bank_col = _detect_bank_col(col_bank)

    def run_extract(
        c_date: int,
        c_owner: int,
        c_acct: int,
        c_title: int,
        c_val: int,
        c_bank: int,
    ) -> List[Dict[str, Any]]:
        entries: List[Dict[str, Any]] = []
        for idx in range(1, len(rows)):  # VBA starts at row 2 (index 1)
            row = rows[idx]
            if not row or len(row) <= max(c_date, c_val):
                continue
            d_val = _parse_date(row[c_date])
            n_val = _parse_number(row[c_val])
            if d_val is None or n_val is None:
                continue

            owner = _clean_text(row[c_owner]) if (c_owner >= 0 and len(row) > c_owner) else ""
            acct = _clean_text(row[c_acct]) if (c_acct >= 0 and len(row) > c_acct) else ""
            title = _clean_text(row[c_title]) if (c_title >= 0 and len(row) > c_title) else ""
            bank = _clean_text(row[c_bank]) if (c_bank >= 0 and len(row) > c_bank) else ""

            parts = [p for p in (owner, acct, title) if p]
            historico = f"{prefix} {' '.join(parts)}".strip() if parts else prefix
            amount = -abs(n_val) if negate_value else n_val
            amount_q = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

            entries.append({
                "date": d_val.isoformat(),
                "date_br": d_val.strftime("%d/%m/%Y"),
                "history": historico,
                "amount": float(amount_q),
                "amount_dec": amount_q,
                "origin": "PAGO" if negate_value else "RECEBIDO",
                "owner": owner,
                "account": acct,
                "title": title,
                "bank": bank,
            })
        return entries

    entries = run_extract(col_date, col_owner, col_acct, col_title, col_val, resolved_bank_col)
    if entries:
        return entries

    # Fallback: detect columns by header labels (in case user exported without leading empty Col A)
    for row in rows[:15]:
        norm_cells = [_norm_key(c) for c in row]
        if any("conciliac" in c or "pagamento" in c for c in norm_cells) and any("corrigido" in c or "valor" in c for c in norm_cells):
            det_date = next((i for i, c in enumerate(norm_cells) if "conciliac" in c), None)
            if det_date is None:
                det_date = next((i for i, c in enumerate(norm_cells) if "pagamento" in c), col_date)
            det_val = next((i for i, c in enumerate(norm_cells) if "corrigido" in c), None)
            if det_val is None:
                det_val = next((i for i, c in enumerate(norm_cells) if c == "valor" or "valor" in c), col_val)
            det_owner = next((i for i, c in enumerate(norm_cells) if "propriet" in c or "fornec" in c or "cliente" in c), -1)
            det_acct = next((i for i, c in enumerate(norm_cells) if c == "conta" or "categoria" in c or "historic" in c), -1)
            det_title = next((i for i, c in enumerate(norm_cells) if "titulo" in c or "documento" in c or "nf" == c), -1)
            det_bank = next((i for i, c in enumerate(norm_cells) if c == "banco" or c.startswith("banco ")), -1)
            return run_extract(det_date, det_owner, det_acct, det_title, det_val, det_bank)

    return entries


_EXTRATO_SKIP_PREFIXES = (
    "saldo anterior",
    "saldo inicial",
    "saldo final",
    "saldo do dia",
    "saldo total",
    "saldo disponivel",
    "saldo em ",
    "s a l d o",
    "total",
    "subtotal",
)

_EXTRATO_STOP_SECTIONS = (
    "ultimos lancamentos",
    "lancamentos futuros",
    "saldos por periodo",
)


def _is_extrato_stop_row(row: List[Any]) -> bool:
    """Detects secondary sections appended after the monthly statement (e.g. Bradesco 'Últimos Lançamentos')."""
    for cell in row[:3]:
        if isinstance(cell, str) and cell.strip():
            t = _norm_key(cell)
            if any(t == s or t.startswith(s) for s in _EXTRATO_STOP_SECTIONS):
                return True
    return False


def _is_extrato_non_tx_row(row: List[Any], hist_col: int = -1, include_aplic_aut: bool = False) -> bool:
    """Returns True for balance summary / total / internal auto-application rows that must not be summed."""
    texts: List[str] = []
    if hist_col >= 0 and len(row) > hist_col and row[hist_col] is not None:
        texts.append(_norm_key(row[hist_col]))
    else:
        for cell in row:
            if isinstance(cell, str) and cell.strip():
                texts.append(_norm_key(cell))

    for t in texts:
        if not t:
            continue
        if t == "saldo" or any(t.startswith(p) for p in _EXTRATO_SKIP_PREFIXES):
            return True
        if include_aplic_aut and ("apl aplic aut" in t or "res aplic aut" in t):
            continue
        if (
            "aplic aut" in t
            or "res/apl aplic" in t
            or "resg aut" in t
            or "bb rende facil" in t
            or "aplicacao contamax" in t
            or "resgate contamax" in t
        ) and not any(k in t for k in ("rend", "juros", "irrf", "iof")) or t.startswith("bb rende facil"):
            return True
    return False


def _parse_extrato_value(raw_val: Any, dc_flag: Any = None) -> Optional[Decimal]:
    """Parses a bank statement amount, honoring trailing D/C indicators or a separate D/C column."""
    if raw_val is None or isinstance(raw_val, bool):
        return None
    s_raw = str(raw_val).replace("\xa0", " ").strip()
    if not s_raw:
        return None

    # Handle trailing D / C / DB / CR markers inside the value cell itself (e.g. "1.234,56 D")
    inline_sign: Optional[int] = None
    m_dc = re.match(r"^(.*?)\s*([DC]|DB|CR)\s*$", s_raw, flags=re.IGNORECASE)
    if m_dc and m_dc.group(1).strip():
        tag = m_dc.group(2).upper()
        s_clean = m_dc.group(1).strip()
        parsed_inline = _parse_number(s_clean)
        if parsed_inline is not None:
            inline_sign = -1 if tag in ("D", "DB") else 1
            num = parsed_inline
        else:
            num = _parse_number(raw_val)
    else:
        num = _parse_number(raw_val)

    if num is None:
        return None

    if inline_sign is not None:
        num = -abs(num) if inline_sign < 0 else abs(num)
    elif dc_flag is not None:
        flag = _norm_key(dc_flag)
        if flag in ("d", "deb", "debito", "db", "saida", "-"):
            num = -abs(num)
        elif flag in ("c", "cred", "credito", "cr", "entrada", "+"):
            num = abs(num)

    return num


def _extract_extrato_rows(rows: List[List[Any]], include_aplic_aut: bool = False) -> List[Dict[str, Any]]:
    """
    Extracts bank statement rows robustly across Brazilian bank exports:
      1. Detects header row dynamically (Data + Valor, or Data + Crédito/Débito, ignoring Saldo columns)
         and skips summary/balance lines (SALDO ANTERIOR, SALDO DO DIA, TOTAL, APLIC AUT MAIS).
      2. Falls back to the classic ELYON macro layout (Col A = Data, Col E = Valor) when no
         explicit header row is detected.
    """
    if not rows:
        return []

    def _run_single_val(start_idx: int, c_date: int, c_val: int, c_hist: int = -1, c_dc: int = -1) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for idx in range(start_idx, len(rows)):
            row = rows[idx]
            if not row:
                continue
            if out and _is_extrato_stop_row(row):
                break
            if len(row) <= max(c_date, c_val):
                continue
            if _is_extrato_non_tx_row(row, c_hist, include_aplic_aut=include_aplic_aut):
                continue
            d_val = _parse_date(row[c_date])
            dc_flag = row[c_dc] if (c_dc >= 0 and len(row) > c_dc) else None
            n_val = _parse_extrato_value(row[c_val], dc_flag)
            if d_val is None or n_val is None:
                continue
            amt_q = n_val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            hist_txt = _clean_text(row[c_hist]) if (c_hist >= 0 and len(row) > c_hist) else ""
            if not hist_txt:
                hist_txt = " ".join(
                    _clean_text(c) for i_c, c in enumerate(row)
                    if i_c not in (c_date, c_val, c_dc) and isinstance(c, str) and _clean_text(c)
                )[:120]
            out.append({
                "date": d_val.isoformat(),
                "date_br": d_val.strftime("%d/%m/%Y"),
                "history": hist_txt or "Lançamento de Extrato",
                "amount": float(amt_q),
                "amount_dec": amt_q,
            })
        return out

    def _run_credit_debit(start_idx: int, c_date: int, c_cred: int, c_deb: int, c_hist: int = -1) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for idx in range(start_idx, len(rows)):
            row = rows[idx]
            if not row:
                continue
            if out and _is_extrato_stop_row(row):
                break
            if len(row) <= c_date:
                continue
            if _is_extrato_non_tx_row(row, c_hist, include_aplic_aut=include_aplic_aut):
                continue
            d_val = _parse_date(row[c_date])
            if d_val is None:
                continue
            cred_raw = row[c_cred] if (c_cred >= 0 and len(row) > c_cred) else None
            deb_raw = row[c_deb] if (c_deb >= 0 and len(row) > c_deb) else None
            c_num = _parse_number(cred_raw)
            d_num = _parse_number(deb_raw)
            if c_num is None and d_num is None:
                continue
            c_dec = c_num if c_num is not None else Decimal("0.00")
            d_dec = d_num if d_num is not None else Decimal("0.00")
            # Bank statement convention: Crédito = inflow (+), Débito = outflow (-)
            if c_dec != 0 and d_dec == 0:
                net = c_dec
            elif d_dec != 0 and c_dec == 0:
                net = -abs(d_dec)
            else:
                net = c_dec - abs(d_dec)
            amt_q = net.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            hist_txt = _clean_text(row[c_hist]) if (c_hist >= 0 and len(row) > c_hist) else ""
            if not hist_txt:
                hist_txt = " ".join(
                    _clean_text(c) for i_c, c in enumerate(row)
                    if i_c not in (c_date, c_cred, c_deb) and isinstance(c, str) and _clean_text(c)
                )[:120]
            out.append({
                "date": d_val.isoformat(),
                "date_br": d_val.strftime("%d/%m/%Y"),
                "history": hist_txt or "Lançamento de Extrato",
                "amount": float(amt_q),
                "amount_dec": amt_q,
            })
        return out

    # 1. Dynamic header detection across the first 50 rows (handles Itaú, BB, Bradesco, Santander, CEF, etc.)
    for hdr_idx, row in enumerate(rows[:50]):
        if not row:
            continue
        norm_cells = [_norm_key(c) for c in row]
        det_date = next(
            (i for i, c in enumerate(norm_cells) if c == "data" or c.startswith("data ") or c in ("dt", "dt.", "data/hora")),
            None,
        )
        if det_date is None:
            continue

        det_hist = next(
            (
                i
                for i, c in enumerate(norm_cells)
                if i != det_date
                and any(k in c for k in ("lancamento", "historic", "descri", "moviment", "detalhe", "operacao"))
                and "valor" not in c
                and "saldo" not in c
                and not c.startswith(("cod", "codigo", "num", "nr"))
            ),
            -1,
        )
        det_dc = next(
            (
                i
                for i, c in enumerate(norm_cells)
                if c in ("d/c", "dc", "c/d", "sinal", "natureza", "tipo", "inf.", "inf", "indicador")
            ),
            -1,
        )
        det_val = next(
            (
                i
                for i, c in enumerate(norm_cells)
                if ("valor" in c or c in ("vlr", "vlr.", "quantia", "montante"))
                and "saldo" not in c
                and "credito" not in c
                and "debito" not in c
            ),
            None,
        )
        det_cred = next(
            (
                i
                for i, c in enumerate(norm_cells)
                if ("credito" in c or "entrada" in c or c in ("cred", "cred."))
                and "saldo" not in c
            ),
            None,
        )
        det_deb = next(
            (
                i
                for i, c in enumerate(norm_cells)
                if ("debito" in c or "saida" in c or c in ("deb", "deb."))
                and "saldo" not in c
            ),
            None,
        )

        if det_val is not None:
            entries = _run_single_val(hdr_idx + 1, det_date, det_val, det_hist, det_dc)
            if entries:
                return entries
        if det_cred is not None or det_deb is not None:
            entries = _run_credit_debit(
                hdr_idx + 1,
                det_date,
                det_cred if det_cred is not None else -1,
                det_deb if det_deb is not None else -1,
                det_hist,
            )
            if entries:
                return entries

    # 2. Classic ELYON macro fallback: Col A (0) = Data, Col E (4) = Valor
    entries = _run_single_val(1, 0, 4)
    if entries:
        return entries

    # 3. Last-resort positional scan: find first column with valid dates and first numeric non-balance column
    for c_date in range(min(4, max((len(r) for r in rows[:30]), default=0))):
        dated_rows = [r for r in rows[1:60] if len(r) > c_date and _parse_date(r[c_date]) is not None]
        if len(dated_rows) < 2:
            continue
        max_cols = max((len(r) for r in dated_rows), default=0)
        for c_val in range(max_cols):
            if c_val == c_date:
                continue
            num_hits = sum(1 for r in dated_rows if len(r) > c_val and _parse_extrato_value(r[c_val]) is not None)
            if num_hits >= max(2, len(dated_rows) // 2):
                entries = _run_single_val(1, c_date, c_val)
                if entries:
                    return entries

    return []


_PT_MONTHS = {
    "janeiro": 1, "fevereiro": 2, "marco": 3, "abril": 4, "maio": 5, "junho": 6,
    "julho": 7, "agosto": 8, "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12,
}


def _pdf_quick_head_text(pdf_path: str, max_pages: int = 2) -> str:
    """Fast text sniff via pypdf (avoids slow pdfplumber vector-curve parsing on scanned/outlined PDFs)."""
    try:
        from pypdf import PdfReader

        reader = PdfReader(pdf_path)
        parts = []
        for page in reader.pages[:max_pages]:
            parts.append(page.extract_text() or "")
        return "\n".join(parts)
    except Exception:
        return ""


def _extract_santander_consolidado_pdf(pdf_path: str) -> Optional[List[Dict[str, Any]]]:
    """
    Dedicated parser for Santander PJ 'EXTRATO CONSOLIDADO INTELIGENTE' PDFs:
    - Reads only the 'Conta Corrente -> Movimentação' section (stops at 'Saldos por Período' / 'Investimentos').
    - Carries forward the DD/MM date across multiple transactions on the same day.
    - Handles trailing '-' for debits, strips daily ending balance column, and skips internal ContaMax sweeps.
    Returns None if the PDF is not in this Santander layout.
    """
    quick_norm = _norm_key(_pdf_quick_head_text(pdf_path, 2))
    if not quick_norm or (
        "extrato consolidado inteligente" not in quick_norm
        and not ("data" in quick_norm and "movimentos" in quick_norm and "saldo" in quick_norm)
    ):
        return None

    import pdfplumber

    full_lines: List[str] = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages[:2]:
            txt = page.extract_text() or ""
            full_lines.extend(txt.splitlines())

        full_norm = _norm_key("\n".join(full_lines[:40]))
        if "extrato consolidado inteligente" not in full_norm and not any(
            "data" in _norm_key(l) and "movimentos" in _norm_key(l) and "saldo" in _norm_key(l)
            for l in full_lines[:120]
        ):
            return None

        for page in pdf.pages[2:]:
            txt = page.extract_text() or ""
            full_lines.extend(txt.splitlines())

    # Detect reference year (e.g. "outubro/2026" or "01/10/2026")
    ref_year = dt.date.today().year
    for line in full_lines[:60]:
        nk = _norm_key(line)
        m_my = re.search(r"\b(" + "|".join(_PT_MONTHS.keys()) + r")\s*/\s*(\d{4})\b", nk)
        if m_my:
            ref_year = int(m_my.group(2))
            break
        m_yr = re.search(r"\b\d{2}/\d{2}/(\d{4})\b", line)
        if m_yr:
            ref_year = int(m_yr.group(1))
            break

    in_section = False
    current_date: Optional[dt.date] = None
    out: List[Dict[str, Any]] = []
    # Matches Brazilian currency tokens at the end of the line (e.g. 13,50- or 30.000,00 or 0,00)
    money_re = re.compile(r"(?<!\d)(\d{1,3}(?:\.\d{3})*,\d{2})(-)?(?=\s|$)")

    for raw_line in full_lines:
        line = re.sub(r"\s+", " ", raw_line).strip()
        if not line:
            continue
        nk = _norm_key(line)

        if not in_section:
            if "data" in nk and "descricao" in nk and "movimentos" in nk:
                in_section = True
            continue

        # End of Conta Corrente Movimentação section
        if (
            nk.startswith("saldos por periodo")
            or nk.startswith("creditos contratados")
            or nk.startswith("investimentos")
            or nk.startswith("contamax empresarial")
            or nk.startswith("pacote de servicos")
            or nk.startswith("voce e seu dinheiro")
        ):
            break

        # Skip page headers/footers and repeated column titles inside the section
        if (
            nk.startswith("extrato consolidado inteligente")
            or nk.startswith("extrato_pj_")
            or nk.startswith("balp_")
            or nk.startswith("pagina:")
            or nk in ("creditos debitos", "movimentacao", "conta corrente")
            or ("data" in nk and "descricao" in nk and "movimentos" in nk)
            or re.match(r"^(" + "|".join(_PT_MONTHS.keys()) + r")/\d{4}$", nk)
            or nk.startswith("saldo em ")
        ):
            continue

        # Optional leading DD/MM (only printed on the first transaction of each day)
        rest = line
        m_day = re.match(r"^(\d{2})/(\d{2})(?:/(\d{2,4}))?\s+(.*)$", line)
        if m_day:
            d_i, mo_i = int(m_day.group(1)), int(m_day.group(2))
            yr_i = int(m_day.group(3)) if m_day.group(3) else ref_year
            if yr_i < 100:
                yr_i += 2000
            try:
                current_date = dt.date(yr_i, mo_i, d_i)
                rest = m_day.group(4).strip()
            except ValueError:
                pass

        if current_date is None:
            continue

        # Extract money amounts (if 2 amounts appear at the right, the 1st is the movement and the 2nd is the daily balance)
        matches = list(money_re.finditer(rest))
        if not matches:
            continue

        # Check description before the first matched monetary amount
        desc_part = _norm_key(rest[: matches[0].start()])
        if not desc_part:
            continue
        if (
            desc_part.startswith("saldo")
            or "aplicacao contamax" in desc_part
            or "resgate contamax" in desc_part
        ):
            continue

        m_val = matches[0]
        amt_str = m_val.group(1).replace(".", "").replace(",", ".")
        is_neg = m_val.group(2) == "-"
        try:
            amt_dec = Decimal(amt_str)
            if is_neg:
                amt_dec = -amt_dec
            amt_q = amt_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        except InvalidOperation:
            continue

        out.append({
            "date": current_date.isoformat(),
            "date_br": current_date.strftime("%d/%m/%Y"),
            "history": _clean_text(rest[: matches[0].start()]) or "Lançamento Santander",
            "amount": float(amt_q),
            "amount_dec": amt_q,
        })

    return out


def _extract_itau_mensal_pdf(pdf_path: str, include_aplic_aut: bool = False) -> Optional[List[Dict[str, Any]]]:
    """
    Dedicated parser for Itaú 'extrato mensal' consolidated PDFs (supports single or multiple accounts in one PDF):
    - Reads each 'Conta Corrente | Movimentação' table and stops at 'Saldo em C/C' / 'Saldo final' / 'totalizador'.
    - Strips left-margin legend notes that pdfplumber merges on page 1 before the DD/MM column.
    - Carries forward DD/MM across multiple lines on the same day.
    - Handles trailing '-' for debits, strips the right-hand balance column, skips internal Aplic Aut Mais
      sweeps (Apl/Res/SALDO APLIC AUT MAIS), and keeps real income like 'Rend Pago Aplic Aut Mais'.
    Returns None if the PDF is not in this Itaú monthly layout.
    """
    quick_norm = _norm_key(_pdf_quick_head_text(pdf_path, 2))
    if not quick_norm or "extrato mensal" not in quick_norm:
        return None

    import pdfplumber

    full_lines: List[str] = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages[:2]:
            txt = page.extract_text() or ""
            full_lines.extend(txt.splitlines())

        head_norm = _norm_key("\n".join(full_lines[:80]))
        if "extrato mensal" not in head_norm or (
            "conta corrente | movimentacao" not in head_norm
            and not ("entradas r$" in head_norm and "saidas r$" in head_norm)
        ):
            return None

        for page in pdf.pages[2:]:
            txt = page.extract_text() or ""
            full_lines.extend(txt.splitlines())

    pt_short_months = {
        "jan": 1, "fev": 2, "mar": 3, "abr": 4, "mai": 5, "jun": 6,
        "jul": 7, "ago": 8, "set": 9, "out": 10, "nov": 11, "dez": 12,
    }

    ref_year = dt.date.today().year
    in_section = False
    current_date: Optional[dt.date] = None
    out: List[Dict[str, Any]] = []

    money_re = re.compile(r"(?<!\d)(\d{1,3}(?:\.\d{3})*,\d{2})(-)?(?=\s|$)")
    # Matches DD/MM either at start of line or right after left-margin legend text on page 1
    legend_date_re = re.compile(
        r"^(?:(?:[A-Z]\s*=\s*[^0-9]+|pela\s+Bolsa\s+de\s+Valores|Para\s+demais\s+siglas[^0-9]*|Explicativas\s+no\s+final\s+do\s+extrato)\s+)?(\d{2})/(\d{2})\s+(.*)$",
        flags=re.IGNORECASE,
    )

    for raw_line in full_lines:
        line = re.sub(r"\s+", " ", raw_line).strip()
        if not line:
            continue
        nk = _norm_key(line)

        # Update reference year from page header (e.g. "extrato mensal ag 3807 cc 02482-7 set 2026")
        m_my = re.search(r"\b(" + "|".join(pt_short_months.keys()) + r")\s+(\d{4})\b", nk)
        if m_my:
            ref_year = int(m_my.group(2))

        if "data" in nk and "descricao" in nk and ("entradas r$" in nk or "saidas r$" in nk):
            in_section = True
            continue

        if not in_section:
            continue

        # End of current account's Movimentação section (another account may start on later pages)
        if (
            nk.startswith("saldo em c/c")
            or nk.startswith("saldo final")
            or nk.startswith("totalizador de aplicacoes")
            or nk.startswith("conta corrente | aplicacoes")
            or nk.startswith("02. investimentos")
            or nk.startswith("notas explicativas")
            or nk.startswith("movimentacao - aplicacoes")
        ):
            in_section = False
            current_date = None
            continue

        # Skip page footers/headers and sub-header lines
        if (
            nk.startswith("extrato mensal")
            or nk.startswith("este material esta disponivel")
            or nk in ("(creditos) (debitos)", "creditos debitos")
            or ("(creditos)" in nk and "(debitos)" in nk)
            or re.match(r"^\d{6}\s+[A-Z0-9]+\s+\d{2}/\d{2}/\d{4}", line)
        ):
            continue

        rest = line
        m_day = legend_date_re.match(line)
        if m_day:
            d_i, mo_i = int(m_day.group(1)), int(m_day.group(2))
            try:
                current_date = dt.date(ref_year, mo_i, d_i)
                rest = m_day.group(3).strip()
            except ValueError:
                pass

        if current_date is None:
            continue

        matches = list(money_re.finditer(rest))
        if not matches:
            continue

        desc_part = _norm_key(rest[: matches[0].start()])
        if not desc_part:
            continue

        # Ignore balance rows (and automatic sweeps Apl/Res Aplic Aut Mais unless include_aplic_aut=True)
        if desc_part.startswith("saldo"):
            continue
        if not include_aplic_aut and (
            desc_part.startswith("apl aplic aut")
            or desc_part.startswith("res aplic aut")
            or ("aplic aut mais" in desc_part and not any(k in desc_part for k in ("rend", "juros", "irrf", "iof")))
        ):
            continue

        m_val = matches[0]
        amt_str = m_val.group(1).replace(".", "").replace(",", ".")
        is_neg = m_val.group(2) == "-"
        try:
            amt_dec = Decimal(amt_str)
            if is_neg:
                amt_dec = -amt_dec
            amt_q = amt_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        except InvalidOperation:
            continue

        out.append({
            "date": current_date.isoformat(),
            "date_br": current_date.strftime("%d/%m/%Y"),
            "history": _clean_text(rest[: matches[0].start()]) or "Lançamento Itaú",
            "amount": float(amt_q),
            "amount_dec": amt_q,
        })

    return out


def _pdf_cache_path(pdf_path: str, include_aplic_aut: bool) -> Optional[Path]:
    try:
        import hashlib
        from app.config import DATA_DIR

        h = hashlib.sha256()
        with open(pdf_path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        cache_dir = Path(DATA_DIR) / "ocr_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        suffix = "aplic1" if include_aplic_aut else "aplic0"
        return cache_dir / f"extrato_v1_{h.hexdigest()}_{suffix}.json"
    except Exception:
        return None


def _extract_extrato_from_pdf(pdf_path: str, include_aplic_aut: bool = False) -> List[Dict[str, Any]]:
    """Parses a bank statement PDF (Santander Consolidado, Itaú Mensal, or generic bank_extractor) with SHA-256 disk cache."""
    import json

    cache_file = _pdf_cache_path(pdf_path, include_aplic_aut)
    if cache_file and cache_file.exists():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(cached, list) and cached:
                out_cached: List[Dict[str, Any]] = []
                for item in cached:
                    amt_q = Decimal(str(item["amount"])).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    out_cached.append({
                        "date": item["date"],
                        "date_br": item["date_br"],
                        "history": item["history"],
                        "amount": float(amt_q),
                        "amount_dec": amt_q,
                    })
                return out_cached
        except Exception:
            pass

    def _save_cache(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if cache_file and entries:
            try:
                serializable = [
                    {
                        "date": e["date"],
                        "date_br": e["date_br"],
                        "history": e["history"],
                        "amount": float(e["amount"]),
                    }
                    for e in entries
                ]
                cache_file.write_text(json.dumps(serializable, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass
        return entries

    santander_entries = _extract_santander_consolidado_pdf(pdf_path)
    if santander_entries is not None:
        return _save_cache(santander_entries)

    itau_entries = _extract_itau_mensal_pdf(pdf_path, include_aplic_aut=include_aplic_aut)
    if itau_entries is not None:
        return _save_cache(itau_entries)

    from app.engine.bank_extractor import parse_bank_statement_file

    parsed = parse_bank_statement_file(pdf_path)
    out: List[Dict[str, Any]] = []
    for tx in parsed.get("transactions", []):
        if tx.get("internal"):
            hist_l = _norm_key(tx.get("history") or tx.get("description") or "")
            if not (include_aplic_aut and ("apl aplic aut" in hist_l or "res aplic aut" in hist_l)):
                continue
        d_val = _parse_date(tx.get("trans_date") or tx.get("date"))
        n_val = _parse_number(tx.get("amount"))
        if d_val is None or n_val is None:
            continue
        amt_q = n_val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        out.append({
            "date": d_val.isoformat(),
            "date_br": d_val.strftime("%d/%m/%Y"),
            "history": _clean_text(tx.get("history") or tx.get("description") or "") or "Lançamento de Extrato",
            "amount": float(amt_q),
            "amount_dec": amt_q,
        })
    return _save_cache(out)


def _extract_extrato_from_workbook(ep: str, include_aplic_aut: bool = False) -> List[Dict[str, Any]]:
    """
    Extracts bank statement rows from an Excel/CSV workbook.
    Supports both single-sheet exports ('Extrato') AND multi-sheet PDF-to-Excel conversions
    ('Table 1', 'Table 2', 'Table 3' / 'Page 1', 'Page 2' where sheet 2+ may omit the header row).
    """
    s_ext = _read_all_sheets(ep)
    if not s_ext:
        return []
    preferred = _find_sheet_by_keywords(s_ext, ("extrato", "lancament", "moviment"))
    if preferred is not None:
        parsed_pref = _extract_extrato_rows(preferred, include_aplic_aut=include_aplic_aut)
        if parsed_pref:
            return parsed_pref

    # Combine all sheets (handles PDF->Excel converters that split each page into its own sheet)
    combined_rows: List[List[Any]] = []
    for sheet_rows in s_ext.values():
        if sheet_rows:
            combined_rows.extend(sheet_rows)
    parsed_combined = _extract_extrato_rows(combined_rows, include_aplic_aut=include_aplic_aut)
    if parsed_combined:
        return parsed_combined

    # Fallback: collect across all sheets individually
    out_all: List[Dict[str, Any]] = []
    for sheet_rows in s_ext.values():
        out_all.extend(_extract_extrato_rows(sheet_rows, include_aplic_aut=include_aplic_aut))
    return out_all


def build_elyon_result(
    pagos_entries: List[Dict[str, Any]],
    recebidos_entries: List[Dict[str, Any]],
    extrato_entries: List[Dict[str, Any]],
    bank_filter: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Combines Pagos + Recebidos into sorted `Relatório`, and computes daily
    `Conferencia` (Valor Extrato vs Valor Relatório vs Diferença).
    Detects all unique banks from Col N ('Banco') and optionally filters
    Pagos & Recebidos to the user-selected bank.
    """
    # 1. Summarize all available banks across Pagos + Recebidos before filtering
    bank_stats: Dict[str, Dict[str, Any]] = {}
    for entry in [*pagos_entries, *recebidos_entries]:
        b_name = str(entry.get("bank") or "").strip()
        if not b_name:
            continue
        b_key = _norm_key(b_name)
        if b_key not in bank_stats:
            bank_stats[b_key] = {
                "name": b_name,
                "count_pagos": 0,
                "count_recebidos": 0,
                "total_pagos": Decimal("0.00"),
                "total_recebidos": Decimal("0.00"),
            }
        st = bank_stats[b_key]
        if entry["origin"] == "PAGO":
            st["count_pagos"] += 1
            st["total_pagos"] += entry["amount_dec"]
        else:
            st["count_recebidos"] += 1
            st["total_recebidos"] += entry["amount_dec"]

    available_banks = [
        {
            "name": st["name"],
            "count_pagos": st["count_pagos"],
            "count_recebidos": st["count_recebidos"],
            "count_total": st["count_pagos"] + st["count_recebidos"],
            "total_pagos": float(st["total_pagos"].quantize(Decimal("0.01"))),
            "total_recebidos": float(st["total_recebidos"].quantize(Decimal("0.01"))),
            "total_net": float((st["total_recebidos"] + st["total_pagos"]).quantize(Decimal("0.01"))),
        }
        for st in sorted(bank_stats.values(), key=lambda x: x["name"].lower())
    ]

    # 2. Apply bank filter if requested
    raw_filter = str(bank_filter or "").strip()
    selected_bank: Optional[str] = None
    needs_bank_selection = False
    active_pagos = pagos_entries
    active_recebidos = recebidos_entries

    if raw_filter.upper() == "ALL":
        selected_bank = "ALL"
        needs_bank_selection = False
    elif raw_filter:
        norm_target = _norm_key(raw_filter)
        matched_entry = bank_stats.get(norm_target)
        selected_bank = matched_entry["name"] if matched_entry else raw_filter
        active_pagos = [p for p in pagos_entries if _norm_key(p.get("bank", "")) == norm_target]
        active_recebidos = [r for r in recebidos_entries if _norm_key(r.get("bank", "")) == norm_target]
        needs_bank_selection = False
    else:
        if len(available_banks) == 1:
            selected_bank = available_banks[0]["name"]
            needs_bank_selection = False
        elif len(available_banks) > 1:
            selected_bank = None
            needs_bank_selection = True

    relatorio = sorted(
        [*active_pagos, *active_recebidos],
        key=lambda item: (item["date"], 0 if item["origin"] == "RECEBIDO" else 1, item["history"]),
    )

    ext_by_date: Dict[str, Decimal] = {}
    for e in extrato_entries:
        d = e["date"]
        ext_by_date[d] = ext_by_date.get(d, Decimal("0.00")) + e["amount_dec"]

    rel_by_date: Dict[str, Decimal] = {}
    for r in relatorio:
        d = r["date"]
        rel_by_date[d] = rel_by_date.get(d, Decimal("0.00")) + r["amount_dec"]

    all_dates = sorted(set(ext_by_date.keys()) | set(rel_by_date.keys()))
    conferencia: List[Dict[str, Any]] = []
    days_ok = 0
    days_divergent = 0

    for d_iso in all_dates:
        s_ext = ext_by_date.get(d_iso, Decimal("0.00")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        s_rel = rel_by_date.get(d_iso, Decimal("0.00")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        diff = (s_ext - s_rel).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        is_ok = diff == Decimal("0.00")
        if is_ok:
            days_ok += 1
        else:
            days_divergent += 1
        d_obj = dt.date.fromisoformat(d_iso)
        conferencia.append({
            "date": d_iso,
            "date_br": d_obj.strftime("%d/%m/%Y"),
            "valor_extrato": float(s_ext),
            "valor_relatorio": float(s_rel),
            "diferenca": float(diff),
            "status": "OK" if is_ok else "DIVERGENTE",
        })

    total_pagos = sum((p["amount_dec"] for p in active_pagos), Decimal("0.00")).quantize(Decimal("0.01"))
    total_recebidos = sum((r["amount_dec"] for r in active_recebidos), Decimal("0.00")).quantize(Decimal("0.01"))
    total_relatorio = (total_recebidos + total_pagos).quantize(Decimal("0.01"))
    total_extrato = sum(ext_by_date.values(), Decimal("0.00")).quantize(Decimal("0.01"))
    total_diferenca = (total_extrato - total_relatorio).quantize(Decimal("0.01"))

    clean_relatorio = [
        {
            "date": r["date"],
            "date_br": r["date_br"],
            "history": r["history"],
            "amount": r["amount"],
            "origin": r["origin"],
            "owner": r["owner"],
            "account": r["account"],
            "title": r["title"],
            "bank": r.get("bank", ""),
        }
        for r in relatorio
    ]

    clean_extrato = [
        {
            "date": e["date"],
            "date_br": e["date_br"],
            "history": e.get("history") or "Lançamento de Extrato",
            "amount": e["amount"],
        }
        for e in sorted(extrato_entries, key=lambda x: (x["date"], x["amount"]))
    ]

    return {
        "company": "ELYON",
        "selected_bank": selected_bank,
        "needs_bank_selection": needs_bank_selection,
        "available_banks": available_banks,
        "summary": {
            "count_pagos": len(active_pagos),
            "count_recebidos": len(active_recebidos),
            "count_relatorio": len(clean_relatorio),
            "count_extrato": len(extrato_entries),
            "total_pagos": float(total_pagos),
            "total_recebidos": float(total_recebidos),
            "total_relatorio": float(total_relatorio),
            "total_extrato": float(total_extrato),
            "total_diferenca": float(total_diferenca),
            "days_total": len(conferencia),
            "days_ok": days_ok,
            "days_divergent": days_divergent,
        },
        "relatorio": clean_relatorio,
        "conferencia": conferencia,
        "extrato_items": clean_extrato,
    }


def process_elyon_workbook(workbook_path: str, bank_filter: Optional[str] = None) -> Dict[str, Any]:
    """Processes a single .xlsm/.xlsx/.xls workbook containing Pagos, Recebidos and Extrato sheets."""
    sheets = _read_all_sheets(workbook_path)
    pagos_rows = _find_sheet_by_keywords(sheets, ("pago",))
    recebidos_rows = _find_sheet_by_keywords(sheets, ("recebid",))
    extrato_rows = _find_sheet_by_keywords(sheets, ("extrato",))

    if pagos_rows is None and recebidos_rows is None:
        raise ValueError(
            "Abas 'Pagos' e 'Recebidos' não encontradas na planilha. "
            f"Abas detectadas: {', '.join(sheets.keys())}."
        )

    pagos_entries = _extract_pagos_or_recebidos(pagos_rows or [], "PGTO", negate_value=True)
    recebidos_entries = _extract_pagos_or_recebidos(recebidos_rows or [], "RECEBIMENTO", negate_value=False)
    extrato_entries = _extract_extrato_rows(extrato_rows or [])

    if not pagos_entries and not recebidos_entries and not extrato_entries:
        raise ValueError("Nenhum lançamento válido encontrado nas abas Pagos, Recebidos ou Extrato.")

    return build_elyon_result(pagos_entries, recebidos_entries, extrato_entries, bank_filter=bank_filter)


def process_elyon_separate_files(
    pagos_path: Optional[str] = None,
    recebidos_path: Optional[str] = None,
    extrato_path: Optional[str] = None,
    extrato_paths: Optional[List[str]] = None,
    bank_filter: Optional[str] = None,
) -> Dict[str, Any]:
    """Processes separate files (Pagos, Recebidos, and one or more Extratos) for ELYON."""
    pagos_entries: List[Dict[str, Any]] = []
    recebidos_entries: List[Dict[str, Any]] = []
    extrato_entries: List[Dict[str, Any]] = []

    if pagos_path:
        s_pag = _read_all_sheets(pagos_path)
        rows = _find_sheet_by_keywords(s_pag, ("pago",)) or next(iter(s_pag.values()), [])
        pagos_entries = _extract_pagos_or_recebidos(rows, "PGTO", negate_value=True)

    if recebidos_path:
        s_rec = _read_all_sheets(recebidos_path)
        rows = _find_sheet_by_keywords(s_rec, ("recebid",)) or next(iter(s_rec.values()), [])
        recebidos_entries = _extract_pagos_or_recebidos(rows, "RECEBIMENTO", negate_value=False)

    all_extrato_paths: List[str] = []
    if extrato_path:
        all_extrato_paths.append(extrato_path)
    if extrato_paths:
        for ep in extrato_paths:
            if ep and ep not in all_extrato_paths:
                all_extrato_paths.append(ep)

    for ep in all_extrato_paths:
        parsed_ep: List[Dict[str, Any]] = []
        if Path(ep).suffix.lower() == ".pdf":
            parsed_ep = _extract_extrato_from_pdf(ep)
        else:
            parsed_ep = _extract_extrato_from_workbook(ep)
        extrato_entries.extend(parsed_ep)

    if not pagos_entries and not recebidos_entries and not extrato_entries:
        raise ValueError(
            "Nenhum lançamento válido foi encontrado nos arquivos enviados. "
            "Verifique se as colunas F (Data) e J (Valor) em Pagos/Recebidos ou A (Data) e E (Valor) no Extrato estão preenchidas."
        )

    return build_elyon_result(pagos_entries, recebidos_entries, extrato_entries, bank_filter=bank_filter)


def _find_same_sign_subset_sum(
    target_cents: int,
    candidates: List[Tuple[int, int]],
    max_items: int = 8,
    max_nodes: int = 8000,
) -> Optional[List[int]]:
    """
    Finds a subset of 2..max_items candidate indices whose signed cent amounts
    sum exactly to target_cents (all sharing the same sign as target_cents).
    """
    if target_cents == 0 or len(candidates) < 2:
        return None
    target_abs = abs(target_cents)
    sign = 1 if target_cents > 0 else -1
    filtered = [
        (idx, abs(c))
        for idx, c in candidates
        if c != 0 and (1 if c > 0 else -1) == sign and abs(c) < target_abs
    ]
    if len(filtered) < 2:
        return None
    # Fast O(N) check: all remaining same-sign candidates together sum exactly to target (handles 70+ boletos!)
    if sum(v for _, v in filtered) == target_abs:
        return [idx for idx, _ in filtered]
    # Sort descending by magnitude for fast pruning
    filtered.sort(key=lambda x: x[1], reverse=True)
    # Limit pool to at most 40 candidates to keep search instant
    filtered = filtered[:40]
    n = len(filtered)
    suffix_sums = [0] * (n + 1)
    for i in range(n - 1, -1, -1):
        suffix_sums[i] = suffix_sums[i + 1] + filtered[i][1]
    if suffix_sums[0] < target_abs:
        return None

    nodes = [0]
    chosen: List[int] = []

    def dfs(start: int, rem: int, depth: int) -> bool:
        if rem == 0 and depth >= 2:
            return True
        if depth >= max_items or start >= n or rem < 0:
            return False
        if rem > suffix_sums[start]:
            return False
        nodes[0] += 1
        if nodes[0] > max_nodes:
            return False
        for i in range(start, n):
            val = filtered[i][1]
            if val > rem:
                continue
            if rem > suffix_sums[i]:
                break
            chosen.append(filtered[i][0])
            if dfs(i + 1, rem - val, depth + 1):
                return True
            chosen.pop()
            if nodes[0] > max_nodes:
                return False
        return False

    if dfs(0, target_abs, 0):
        return list(chosen)
    return None


def compute_divergent_items(
    extrato_items: List[Dict[str, Any]],
    relatorio_items: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Pairs daily statement items vs report/transformed items:
      1) 1-to-1 by exact amount (in cents) on the same day
      2) 1-to-N (1 Extrato = sum of N Relatorio/Transformado on the same day, same sign)
      3) N-to-1 (sum of N Extrato = 1 Relatorio/Transformado on the same day, same sign)
    and returns all remaining unmatched ('SEM PAR') items sorted by date for direct follow-up.
    """
    ext_by_date: Dict[str, List[Dict[str, Any]]] = {}
    for e in extrato_items or []:
        ext_by_date.setdefault(e["date"], []).append(e)

    rel_by_date: Dict[str, List[Dict[str, Any]]] = {}
    for r in relatorio_items or []:
        rel_by_date.setdefault(r["date"], []).append(r)

    unmatched: List[Dict[str, Any]] = []
    for d_iso in sorted(set(ext_by_date.keys()) | set(rel_by_date.keys())):
        e_list = ext_by_date.get(d_iso, [])
        r_list = rel_by_date.get(d_iso, [])

        e_cents = [int(round(float(e.get("amount", 0)) * 100)) for e in e_list]
        r_cents = [int(round(float(r.get("amount", 0)) * 100)) for r in r_list]

        pool: Dict[int, List[int]] = {}
        for idx, c in enumerate(r_cents):
            pool.setdefault(c, []).append(idx)

        matched_e = set()
        matched_r = set()

        # Pass 1: 1-to-1 exact match
        for e_idx, c in enumerate(e_cents):
            bucket = pool.get(c)
            if bucket:
                matched_e.add(e_idx)
                matched_r.add(bucket.pop(0))

        # Pass 1.5: If the day total itself is OK (exact 0.00 diff), all remaining items on this day are reconciled
        if e_list and r_list and sum(e_cents) == sum(r_cents):
            continue

        # Pass 1.6: Exact match by total of all remaining items of the same sign (e.g., 74 boletos on a day that also has a bank fee)
        for sign_val in (1, -1):
            rem_e_s = [i for i in range(len(e_list)) if i not in matched_e and e_cents[i] * sign_val > 0]
            rem_r_s = [j for j in range(len(r_list)) if j not in matched_r and r_cents[j] * sign_val > 0]
            if rem_e_s and rem_r_s and sum(e_cents[i] for i in rem_e_s) == sum(r_cents[j] for j in rem_r_s):
                matched_e.update(rem_e_s)
                matched_r.update(rem_r_s)

        # Pass 2: 1 Extrato == sum of N Relatorio/Transformado (same day, same sign)
        rem_e_indices = sorted(
            [i for i in range(len(e_list)) if i not in matched_e],
            key=lambda i: abs(e_cents[i]),
            reverse=True,
        )
        for e_idx in rem_e_indices:
            rem_r_cands = [(j, r_cents[j]) for j in range(len(r_list)) if j not in matched_r]
            subset = _find_same_sign_subset_sum(e_cents[e_idx], rem_r_cands)
            if subset:
                matched_e.add(e_idx)
                matched_r.update(subset)

        # Pass 3: sum of N Extrato == 1 Relatorio/Transformado (same day, same sign)
        rem_r_indices = sorted(
            [j for j in range(len(r_list)) if j not in matched_r],
            key=lambda j: abs(r_cents[j]),
            reverse=True,
        )
        for r_idx in rem_r_indices:
            rem_e_cands = [(i, e_cents[i]) for i in range(len(e_list)) if i not in matched_e]
            subset = _find_same_sign_subset_sum(r_cents[r_idx], rem_e_cands)
            if subset:
                matched_r.add(r_idx)
                matched_e.update(subset)

        for e_idx, e in enumerate(e_list):
            if e_idx not in matched_e:
                unmatched.append({
                    "date": d_iso,
                    "date_br": e.get("date_br") or d_iso,
                    "side": "SO NO EXTRATO",
                    "history": e.get("history") or "Lançamento de Extrato",
                    "amount": float(e.get("amount", 0)),
                })

        for r_idx, r in enumerate(r_list):
            if r_idx not in matched_r:
                unmatched.append({
                    "date": d_iso,
                    "date_br": r.get("date_br") or d_iso,
                    "side": "SO NO RELATORIO",
                    "history": r.get("history") or "",
                    "amount": float(r.get("amount", 0)),
                })

    return unmatched


_BANK_FEE_YIELD_RE = re.compile(
    r"\b(?:TAR(?:IFA)?|TAR\/CUSTAS|CUSTAS|IOF|RENDIMENTO|REND\s+PAGO|APLIC\s+AUT|"
    r"RES\s+APLIC|APL\s+APLIC|MANUTENCAO\s+CONTA|PACOTE\s+SERV|CESTA\s+DE\s+SERV|"
    r"JUROS\s+S\/|ENCARGOS|ANUIDADE)\b",
    re.IGNORECASE,
)


def is_bank_fee_or_yield(history: str) -> bool:
    """Returns True when a bank statement description is a typical bank fee, tax (IOF), or yield."""
    h = _norm_key(history or "").upper()
    return bool(_BANK_FEE_YIELD_RE.search(h))


def annotate_d_plus_1_matches(divergent: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Annotates remaining divergent items with `d_plus_1_note` when an exact cent match exists
    on the opposite side within 1..3 calendar days (covering Fri->Mon business-day clearing).
    """
    items = [dict(it) for it in (divergent or [])]
    used = set()
    parsed_dates = []
    for it in items:
        try:
            parsed_dates.append(dt.date.fromisoformat(str(it.get("date") or "")))
        except Exception:
            parsed_dates.append(None)

    for i, a in enumerate(items):
        if i in used or parsed_dates[i] is None:
            continue
        c_a = int(round(float(a.get("amount", 0)) * 100))
        if c_a == 0:
            continue
        best_j = None
        best_delta = 99
        for j, b in enumerate(items):
            if j == i or j in used or parsed_dates[j] is None:
                continue
            if a.get("side") == b.get("side"):
                continue
            c_b = int(round(float(b.get("amount", 0)) * 100))
            if c_a != c_b:
                continue
            delta = abs((parsed_dates[i] - parsed_dates[j]).days)
            if 1 <= delta <= 3 and delta < best_delta:
                best_delta = delta
                best_j = j
        if best_j is not None:
            used.add(i)
            used.add(best_j)
            b = items[best_j]
            items[i]["d_plus_1_note"] = f"Possível D+1 (par em {b.get('date_br') or b.get('date')})"
            items[best_j]["d_plus_1_note"] = f"Possível D+1 (par em {a.get('date_br') or a.get('date')})"
    return items


def append_divergent_items_sheet(
    wb: openpyxl.Workbook,
    extrato_items: List[Dict[str, Any]],
    relatorio_items: List[Dict[str, Any]],
    right_label: str = "Relatório",
) -> None:
    """
    Appends:
      - 'Itens Divergentes' listing operational unmatched items (with D+1 clearing notes)
      - 'Tarifas e Rendimentos' listing bank-only fees/IOF/yields ready for ERP posting
    """
    raw_divergent = compute_divergent_items(extrato_items, relatorio_items)
    if not raw_divergent:
        return

    bank_charges = [
        it for it in raw_divergent
        if it.get("side") == "SO NO EXTRATO" and is_bank_fee_or_yield(it.get("history") or "")
    ]
    real_divergent = annotate_d_plus_1_matches([
        it for it in raw_divergent
        if not (it.get("side") == "SO NO EXTRATO" and is_bank_fee_or_yield(it.get("history") or ""))
    ])

    font_header = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    font_regular = Font(name="Calibri", size=10, color="1E293B")
    font_bold = Font(name="Calibri", size=10, bold=True, color="0F172A")
    font_ext = Font(name="Calibri", size=10, bold=True, color="991B1B")
    font_rel = Font(name="Calibri", size=10, bold=True, color="92400E")
    font_d1 = Font(name="Calibri", size=10, bold=True, color="1D4ED8")

    fill_navy = PatternFill(start_color="991B1B", end_color="991B1B", fill_type="solid")
    fill_teal = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
    fill_ext = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
    fill_rel = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
    fill_d1 = PatternFill(start_color="DBEAFE", end_color="DBEAFE", fill_type="solid")
    fill_total = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
    thin = Side(style="thin", color="CBD5E1")
    border_thin = Border(left=thin, right=thin, top=thin, bottom=thin)

    if real_divergent:
        ws = wb.create_sheet(title="Itens Divergentes")
        headers = ["Data", "Origem da Divergência", "Histórico / Lançamento", "Valor (R$)", "Observação"]
        for col_i, h in enumerate(headers, start=1):
            c = ws.cell(row=1, column=col_i, value=h)
            c.font = font_header
            c.fill = fill_navy
            c.border = border_thin
            c.alignment = Alignment(horizontal="center" if col_i in (1, 2) else ("right" if col_i == 4 else "left"), vertical="center")
        ws.row_dimensions[1].height = 24

        for idx, item in enumerate(real_divergent, start=2):
            d_obj = dt.date.fromisoformat(item["date"])
            c_d = ws.cell(row=idx, column=1, value=d_obj)
            c_d.number_format = "dd/mm/yyyy"
            c_d.alignment = Alignment(horizontal="center")
            c_d.font = font_regular
            c_d.border = border_thin

            is_ext = item["side"] == "SO NO EXTRATO"
            lbl = "Só no Extrato Bancário" if is_ext else f"Só no {right_label}"
            c_s = ws.cell(row=idx, column=2, value=lbl)
            c_s.alignment = Alignment(horizontal="center")
            c_s.font = font_ext if is_ext else font_rel
            c_s.fill = fill_ext if is_ext else fill_rel
            c_s.border = border_thin

            c_h = ws.cell(row=idx, column=3, value=item["history"])
            c_h.font = font_regular
            c_h.border = border_thin

            c_v = ws.cell(row=idx, column=4, value=float(item["amount"]))
            c_v.number_format = "#,##0.00"
            c_v.alignment = Alignment(horizontal="right")
            c_v.font = font_ext if is_ext else font_rel
            c_v.border = border_thin

            note = item.get("d_plus_1_note") or ""
            c_n = ws.cell(row=idx, column=5, value=note)
            c_n.font = font_d1 if note else font_regular
            if note:
                c_n.fill = fill_d1
            c_n.border = border_thin

        last_r = len(real_divergent) + 1
        tot_r = last_r + 1
        ws.cell(row=tot_r, column=1, value="TOTAL").alignment = Alignment(horizontal="center")
        ws.cell(row=tot_r, column=2, value=f"{len(real_divergent)} item(ns)").alignment = Alignment(horizontal="center")
        ws.cell(row=tot_r, column=3, value="Lançamentos sem par no mesmo dia")
        c_sum = ws.cell(row=tot_r, column=4, value=f"=SUM(D2:D{last_r})")
        c_sum.number_format = "#,##0.00"
        c_sum.alignment = Alignment(horizontal="right")
        ws.cell(row=tot_r, column=5, value="")
        for col_i in range(1, 6):
            cell = ws.cell(row=tot_r, column=col_i)
            cell.font = font_bold
            cell.fill = fill_total
            cell.border = border_thin

        ws.freeze_panes = "A2"
        ws.column_dimensions["A"].width = 14
        ws.column_dimensions["B"].width = 24
        ws.column_dimensions["C"].width = 56
        ws.column_dimensions["D"].width = 18
        ws.column_dimensions["E"].width = 30

    if bank_charges:
        ws_bc = wb.create_sheet(title="Tarifas e Rendimentos")
        headers_bc = ["Data", "Tipo", "Histórico (Extrato)", "Valor (R$)"]
        for col_i, h in enumerate(headers_bc, start=1):
            c = ws_bc.cell(row=1, column=col_i, value=h)
            c.font = font_header
            c.fill = fill_teal
            c.border = border_thin
            c.alignment = Alignment(horizontal="center" if col_i in (1, 2) else ("right" if col_i == 4 else "left"), vertical="center")
        ws_bc.row_dimensions[1].height = 24

        for idx, item in enumerate(bank_charges, start=2):
            d_obj = dt.date.fromisoformat(item["date"])
            c_d = ws_bc.cell(row=idx, column=1, value=d_obj)
            c_d.number_format = "dd/mm/yyyy"
            c_d.alignment = Alignment(horizontal="center")
            c_d.font = font_regular
            c_d.border = border_thin

            amt = float(item["amount"])
            tipo_lbl = "Rendimento / Aplicação" if amt > 0 else "Tarifa / Custas / IOF"
            c_t = ws_bc.cell(row=idx, column=2, value=tipo_lbl)
            c_t.alignment = Alignment(horizontal="center")
            c_t.font = font_regular
            c_t.border = border_thin

            c_h = ws_bc.cell(row=idx, column=3, value=item["history"])
            c_h.font = font_regular
            c_h.border = border_thin

            c_v = ws_bc.cell(row=idx, column=4, value=amt)
            c_v.number_format = "#,##0.00"
            c_v.alignment = Alignment(horizontal="right")
            c_v.font = font_ext if amt < 0 else Font(name="Calibri", size=10, bold=True, color="166534")
            c_v.border = border_thin

        last_bc = len(bank_charges) + 1
        tot_bc = last_bc + 1
        ws_bc.cell(row=tot_bc, column=1, value="TOTAL").alignment = Alignment(horizontal="center")
        ws_bc.cell(row=tot_bc, column=2, value=f"{len(bank_charges)} lançamento(s)").alignment = Alignment(horizontal="center")
        ws_bc.cell(row=tot_bc, column=3, value="Lançamentos bancários prontos para contabilização")
        c_sum_bc = ws_bc.cell(row=tot_bc, column=4, value=f"=SUM(D2:D{last_bc})")
        c_sum_bc.number_format = "#,##0.00"
        c_sum_bc.alignment = Alignment(horizontal="right")
        for col_i in range(1, 5):
            cell = ws_bc.cell(row=tot_bc, column=col_i)
            cell.font = font_bold
            cell.fill = fill_total
            cell.border = border_thin

        ws_bc.freeze_panes = "A2"
        ws_bc.column_dimensions["A"].width = 14
        ws_bc.column_dimensions["B"].width = 24
        ws_bc.column_dimensions["C"].width = 56
        ws_bc.column_dimensions["D"].width = 18


def export_divergences_only_excel(
    result: Dict[str, Any],
    out_path: str,
    right_label: str = "Transformado",
) -> str:
    """Exports a compact workbook containing only divergent days, Itens Divergentes (with D+1), and Tarifas e Rendimentos."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Dias Divergentes"

    font_header = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    font_regular = Font(name="Calibri", size=10, color="1E293B")
    font_bold = Font(name="Calibri", size=10, bold=True, color="0F172A")
    font_err = Font(name="Calibri", size=10, bold=True, color="991B1B")
    fill_navy = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
    fill_err = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
    fill_total = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
    thin = Side(style="thin", color="CBD5E1")
    border_thin = Border(left=thin, right=thin, top=thin, bottom=thin)

    headers = ["Data", "Valor Extrato", f"Valor {right_label}", "Diferença", "Status"]
    for col_i, h in enumerate(headers, start=1):
        c = ws.cell(row=1, column=col_i, value=h)
        c.font = font_header
        c.fill = fill_navy
        c.border = border_thin
        c.alignment = Alignment(horizontal="center" if col_i in (1, 5) else "right", vertical="center")
    ws.row_dimensions[1].height = 24

    conf_rows = [r for r in (result.get("conferencia") or []) if r.get("status") != "OK"]
    right_key = "valor_transformado" if "valor_transformado" in (conf_rows[0] if conf_rows else {}) else "valor_relatorio"
    for idx, item in enumerate(conf_rows, start=2):
        d_obj = dt.date.fromisoformat(item["date"])
        c_d = ws.cell(row=idx, column=1, value=d_obj)
        c_d.number_format = "dd/mm/yyyy"
        c_d.alignment = Alignment(horizontal="center")
        c_d.font = font_regular
        c_d.border = border_thin

        c_e = ws.cell(row=idx, column=2, value=float(item.get("valor_extrato", 0)))
        c_e.number_format = "#,##0.00"
        c_e.font = font_regular
        c_e.border = border_thin

        c_r = ws.cell(row=idx, column=3, value=float(item.get(right_key, 0)))
        c_r.number_format = "#,##0.00"
        c_r.font = font_regular
        c_r.border = border_thin

        c_diff = ws.cell(row=idx, column=4, value=f"=B{idx}-C{idx}")
        c_diff.number_format = "#,##0.00"
        c_diff.font = font_err
        c_diff.fill = fill_err
        c_diff.border = border_thin

        c_st = ws.cell(row=idx, column=5, value=item.get("status") or "DIVERGENTE")
        c_st.alignment = Alignment(horizontal="center")
        c_st.font = font_err
        c_st.fill = fill_err
        c_st.border = border_thin

    if conf_rows:
        last_r = len(conf_rows) + 1
        tot_r = last_r + 1
        ws.cell(row=tot_r, column=1, value="TOTAL").alignment = Alignment(horizontal="center")
        ws.cell(row=tot_r, column=2, value=f"=SUM(B2:B{last_r})").number_format = "#,##0.00"
        ws.cell(row=tot_r, column=3, value=f"=SUM(C2:C{last_r})").number_format = "#,##0.00"
        ws.cell(row=tot_r, column=4, value=f"=SUM(D2:D{last_r})").number_format = "#,##0.00"
        ws.cell(row=tot_r, column=5, value=f"{len(conf_rows)} dia(s)").alignment = Alignment(horizontal="center")
        for col_i in range(1, 6):
            cell = ws.cell(row=tot_r, column=col_i)
            cell.font = font_bold
            cell.fill = fill_total
            cell.border = border_thin
    else:
        ws.cell(row=2, column=1, value="Nenhuma divergência encontrada — todos os dias estão OK!").font = Font(name="Calibri", size=10, bold=True, color="166534")

    ws.freeze_panes = "A2"
    ws.column_dimensions["A"].width = 14
    ws.column_dimensions["B"].width = 20
    ws.column_dimensions["C"].width = 22
    ws.column_dimensions["D"].width = 18
    ws.column_dimensions["E"].width = 18

    right_items = result.get("transformado") if "transformado" in result else (result.get("relatorio") or [])
    append_divergent_items_sheet(wb, result.get("extrato_items") or [], right_items, right_label=right_label)
    wb.save(out_path)
    return out_path


def export_elyon_to_excel(result: Dict[str, Any], out_path: str) -> str:
    """
    Exports ELYON's processed `Conferencia` and `Relatório` sheets to a formatted .xlsx workbook
    matching the VBA macro structure (plus live Excel formulas & red divergence highlighting).
    """
    wb = openpyxl.Workbook()

    font_header = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    font_regular = Font(name="Calibri", size=10, color="1E293B")
    font_bold = Font(name="Calibri", size=10, bold=True, color="0F172A")
    font_ok = Font(name="Calibri", size=10, bold=True, color="166534")
    font_err = Font(name="Calibri", size=10, bold=True, color="991B1B")

    fill_navy = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
    fill_ok = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
    fill_err = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
    fill_total = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")

    thin = Side(style="thin", color="CBD5E1")
    border_thin = Border(left=thin, right=thin, top=thin, bottom=thin)

    # 1. ABA CONFERENCIA
    ws_conf = wb.active
    ws_conf.title = "Conferencia"
    conf_headers = ["Data", "Valor Extrato", "Valor Relatório", "Diferença"]
    for col_i, h in enumerate(conf_headers, start=1):
        c = ws_conf.cell(row=1, column=col_i, value=h)
        c.font = font_header
        c.fill = fill_navy
        c.border = border_thin
        c.alignment = Alignment(horizontal="center" if col_i == 1 else "right", vertical="center")
    ws_conf.row_dimensions[1].height = 24

    conf_rows = result.get("conferencia", [])
    for idx, item in enumerate(conf_rows, start=2):
        d_obj = dt.date.fromisoformat(item["date"])
        c_d = ws_conf.cell(row=idx, column=1, value=d_obj)
        c_d.number_format = "dd/mm/yyyy"
        c_d.alignment = Alignment(horizontal="center")

        c_ext = ws_conf.cell(row=idx, column=2, value=float(item["valor_extrato"]))
        c_ext.number_format = "#,##0.00"
        c_ext.alignment = Alignment(horizontal="right")

        c_rel = ws_conf.cell(row=idx, column=3, value=float(item["valor_relatorio"]))
        c_rel.number_format = "#,##0.00"
        c_rel.alignment = Alignment(horizontal="right")

        c_dif = ws_conf.cell(row=idx, column=4, value=f"=ROUND(B{idx}-C{idx},2)")
        c_dif.number_format = "#,##0.00"
        c_dif.alignment = Alignment(horizontal="right")

        is_diff = abs(float(item["diferenca"])) >= 0.005
        for col_i in range(1, 5):
            cell = ws_conf.cell(row=idx, column=col_i)
            cell.border = border_thin
            cell.font = font_err if (col_i == 4 and is_diff) else (font_ok if (col_i == 4 and not is_diff) else font_regular)
            if is_diff and col_i == 4:
                cell.fill = fill_err
            elif not is_diff and col_i == 4:
                cell.fill = fill_ok

    if conf_rows:
        last_conf = len(conf_rows) + 1
        tot_r = last_conf + 1
        ws_conf.cell(row=tot_r, column=1, value="TOTAL").font = font_bold
        ws_conf.cell(row=tot_r, column=1).alignment = Alignment(horizontal="center")
        ws_conf.cell(row=tot_r, column=2, value=f"=SUM(B2:B{last_conf})").number_format = "#,##0.00"
        ws_conf.cell(row=tot_r, column=3, value=f"=SUM(C2:C{last_conf})").number_format = "#,##0.00"
        ws_conf.cell(row=tot_r, column=4, value=f"=ROUND(B{tot_r}-C{tot_r},2)").number_format = "#,##0.00"
        for col_i in range(1, 5):
            c = ws_conf.cell(row=tot_r, column=col_i)
            c.font = font_bold
            c.fill = fill_total
            c.border = border_thin
            if col_i > 1:
                c.alignment = Alignment(horizontal="right")

        ws_conf.conditional_formatting.add(
            f"D2:D{last_conf}",
            CellIsRule(operator="notEqual", formula=["0"], fill=fill_err, font=font_err),
        )
        ws_conf.conditional_formatting.add(
            f"D2:D{last_conf}",
            CellIsRule(operator="equal", formula=["0"], fill=fill_ok, font=font_ok),
        )

    ws_conf.freeze_panes = "A2"
    ws_conf.column_dimensions["A"].width = 14
    ws_conf.column_dimensions["B"].width = 20
    ws_conf.column_dimensions["C"].width = 20
    ws_conf.column_dimensions["D"].width = 20

    # 2. ABA RELATÓRIO (exact columns A1:C1 = Data, Título, Valor)
    ws_rel = wb.create_sheet(title="Relatório")
    rel_headers = ["Data", "Título", "Valor"]
    for col_i, h in enumerate(rel_headers, start=1):
        c = ws_rel.cell(row=1, column=col_i, value=h)
        c.font = font_header
        c.fill = fill_navy
        c.border = border_thin
        c.alignment = Alignment(horizontal="center" if col_i == 1 else ("right" if col_i == 3 else "left"), vertical="center")
    ws_rel.row_dimensions[1].height = 24

    rel_rows = result.get("relatorio", [])
    for idx, item in enumerate(rel_rows, start=2):
        d_obj = dt.date.fromisoformat(item["date"])
        c_d = ws_rel.cell(row=idx, column=1, value=d_obj)
        c_d.number_format = "dd/mm/yyyy"
        c_d.alignment = Alignment(horizontal="center")
        c_d.font = font_regular
        c_d.border = border_thin

        c_t = ws_rel.cell(row=idx, column=2, value=item["history"])
        c_t.font = font_regular
        c_t.border = border_thin

        c_v = ws_rel.cell(row=idx, column=3, value=float(item["amount"]))
        c_v.number_format = "#,##0.00"
        c_v.alignment = Alignment(horizontal="right")
        c_v.font = font_err if float(item["amount"]) < 0 else font_ok
        c_v.border = border_thin

    ws_rel.freeze_panes = "A2"
    ws_rel.column_dimensions["A"].width = 14
    ws_rel.column_dimensions["B"].width = 78
    ws_rel.column_dimensions["C"].width = 18

    if result.get("extrato_items"):
        append_divergent_items_sheet(
            wb,
            result.get("extrato_items", []),
            result.get("relatorio", []),
            right_label="Relatório ELYON",
        )

    wb.save(out_path)
    return out_path
