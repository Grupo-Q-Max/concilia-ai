"""
CONCILIA AI - Bank PDF Parser & Converter
Extracts transactions from bank statements (PDF, Excel, CSV) such as:
- Banco Itaú / Itaú Ahead / Itaú Empresas
- Banco Bradesco
- Banco Santander
- Banco do Brasil
- Caixa Econômica Federal
- Banco Inter, etc.

Outputs structured data and converts PDF bank statements into standard Excel (.xlsx).
"""
import io
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Dict, Any, List, Optional, Tuple
from pathlib import Path
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None


def clean_currency(val_str: str) -> Decimal:
    """Converts Brazilian currency strings (e.g. '1.842,23', '-50,00', '100,00 D', '200,00-') to Decimal."""
    if not val_str:
        return Decimal("0.00")
    s = str(val_str).strip()
    is_negative = False
    
    if s.endswith("-") or s.startswith("-"):
        is_negative = True
        s = s.replace("-", "").strip()
    if s.upper().endswith("D"):
        is_negative = True
        s = s[:-1].strip()
    elif s.upper().endswith("C"):
        s = s[:-1].strip()
        
    s = s.replace("R$", "").replace(" ", "").replace(".", "").replace(",", ".")
    try:
        val = Decimal(s)
        return -val if is_negative else val
    except InvalidOperation:
        return Decimal("0.00")


def extract_cpf_cnpj(text: str) -> Optional[str]:
    """Finds CPF or CNPJ in text."""
    cnpj_match = re.search(r"\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b", text)
    if cnpj_match:
        return cnpj_match.group(0)
    cpf_match = re.search(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b", text)
    if cpf_match:
        return cpf_match.group(0)
    return None


def extract_counterparty(description: str) -> str:
    """Extracts counterparty/razao social from transaction description."""
    desc = description.strip()
    # Strip common banking prefixes
    cleaned = re.sub(
        r"^(PIX\s+(TRANSF|RECEBIDO|ENVIADO)|TED\s+(RECEBIDA|ENVIADA)|DOC|PAGAMENTO|PAGTO|PGTO|RECEBIMENTO|REC\b|TRANSF\b|TAR\b|TARIFA|SISDEB|DEBITO\s+AUTOMATICO|DEB\s+AUT|COMPRA\s+CARTAO)\s*[-:]*\s*",
        "",
        desc,
        flags=re.IGNORECASE
    )
    # Strip CPF/CNPJ if inside
    cleaned = re.sub(r"\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b", "", cleaned)
    cleaned = re.sub(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b", "", cleaned)
    # Strip date patterns inside
    cleaned = re.sub(r"\b\d{2}/\d{2}(/\d{2,4})?\b", "", cleaned)
    # If there's an agency/account pattern
    cleaned = re.sub(r"\bAG\s*\d+\s*C/C\s*\d+[-0-9]*\b", "", cleaned, flags=re.IGNORECASE)
    cleaned = " ".join(cleaned.split()).strip(" -/|:")
    return cleaned if len(cleaned) >= 3 else desc


class BankStatementParser:
    """Parses bank statements from PDF or Excel into normalized transactions."""

    DATE_RE = re.compile(r"^(\d{2}/\d{2}(?:/\d{2,4})?)\b")
    VALUE_RE = re.compile(r"([+-]?\s*R?\$?\s*[\d\.]*,\d{2}\s*[-+DC]?)", re.IGNORECASE)

    def __init__(self):
        pass

    def parse_pdf(self, pdf_file_path: str) -> Dict[str, Any]:
        """Parses a bank PDF into statement metadata and transaction rows."""
        if not PdfReader:
            raise RuntimeError("pypdf is not installed. Please install pypdf to parse PDF bank statements.")

        reader = PdfReader(pdf_file_path)
        raw_text_pages: List[str] = []
        for p in reader.pages:
            t = p.extract_text() or ""
            raw_text_pages.append(t)

        full_text = "\n".join(raw_text_pages)
        return self._parse_raw_text(full_text, file_name=Path(pdf_file_path).name)

    def parse_pdf_bytes(self, pdf_bytes: bytes, file_name: str = "extrato.pdf") -> Dict[str, Any]:
        """Parses bank PDF bytes into structured data."""
        if not PdfReader:
            raise RuntimeError("pypdf is not installed.")

        stream = io.BytesIO(pdf_bytes)
        reader = PdfReader(stream)
        raw_text_pages = [p.extract_text() or "" for p in reader.pages]
        full_text = "\n".join(raw_text_pages)
        return self._parse_raw_text(full_text, file_name=file_name)

    def _parse_raw_text(self, text: str, file_name: str = "") -> Dict[str, Any]:
        lines = [line.strip() for line in text.split("\n") if line.strip()]
        
        # 1. Detect Bank
        bank_name = "Banco Itaú" if "ITAÚ" in text.upper() or "ITAU" in text.upper() else "Instituição Financeira"
        if "BRADESCO" in text.upper():
            bank_name = "Banco Bradesco"
        elif "SANTANDER" in text.upper():
            bank_name = "Banco Santander"
        elif "BANCO DO BRASIL" in text.upper() or "BB.COM.BR" in text.upper():
            bank_name = "Banco do Brasil"
        elif "CAIXA ECONOMICA" in text.upper() or "CEF" in text.upper():
            bank_name = "Caixa Econômica Federal"
        elif "BANCO INTER" in text.upper() or "INTER" in text.upper():
            bank_name = "Banco Inter"

        # 2. Detect Company & Period & Account
        company_name = "EMPRESA NÃO IDENTIFICADA"
        cnpj = None
        period = "N/D"
        agency_account = "N/D"
        initial_balance = Decimal("0.00")
        final_balance = Decimal("0.00")
        has_initial_balance = False
        has_final_balance = False

        # Regex for period: DD/MM/YYYY a DD/MM/YYYY
        period_match = re.search(r"(\d{2}/\d{2}/\d{4})\s*(?:a|à|-|ate)\s*(\d{2}/\d{2}/\d{4})", text, re.IGNORECASE)
        if period_match:
            period = f"{period_match.group(1)} a {period_match.group(2)}"
        else:
            # Fallback for MM/YYYY
            m_match = re.search(r"\b(0[1-9]|1[0-2])/(20\d{2})\b", text)
            if m_match:
                period = f"{m_match.group(1)}/{m_match.group(2)}"

        # Search for company / CNPJ
        cnpj = extract_cpf_cnpj(text)
        for line in lines[:25]:
            if any(term in line.upper() for term in ["LTDA", "S.A.", "S/A", "EIRELI", "ME", "EPP"]):
                company_name = line
                break

        # Search for initial / final balance in header/footer
        for line in lines:
            upper = line.upper()
            if "SALDO ANTERIOR" in upper or "SALDO INICIAL" in upper:
                val_match = re.search(r"[\d\.,]+(?:\s*[-+DC])?", line)
                if val_match:
                    vals = re.findall(r"[\d\.]*,\d{2}(?:\s*[-+DC])?", line)
                    if vals:
                        initial_balance = clean_currency(vals[-1])
                        has_initial_balance = True
            elif "SALDO FINAL" in upper or "SALDO ATUAL" in upper or "SALDO EM " in upper:
                vals = re.findall(r"[\d\.]*,\d{2}(?:\s*[-+DC])?", line)
                if vals:
                    final_balance = clean_currency(vals[-1])
                    has_final_balance = True

        # 3. Extract Transactions
        transactions: List[Dict[str, Any]] = []
        current_year = datetime.now().year
        # Extract default year from period if available
        if period and len(period) >= 10:
            y_match = re.search(r"20\d{2}", period)
            if y_match:
                current_year = int(y_match.group(0))

        for idx, line in enumerate(lines):
            # Check if line begins with date: DD/MM or DD/MM/YYYY
            date_match = self.DATE_RE.match(line)
            if not date_match:
                continue

            raw_date = date_match.group(1)
            date_str = raw_date
            if len(raw_date) == 5:  # DD/MM
                date_str = f"{raw_date}/{current_year}"

            # Extract numbers with decimal comma
            val_candidates = re.findall(r"[\d\.]*,\d{2}(?:\s*[-+DC])?", line)
            if not val_candidates:
                continue

            # In typical bank lines: [Date] [Description] [Doc] [Amount] [Balance optional]
            # If two values, first is transaction amount, second is running balance.
            raw_value = val_candidates[0]
            raw_balance = val_candidates[1] if len(val_candidates) > 1 else None

            amount = clean_currency(raw_value)
            # Remove date and values from line to isolate description
            desc_part = line[len(raw_date):].strip()
            for v in val_candidates:
                desc_part = desc_part.replace(v, "").strip()

            # Clean extra tokens from description
            desc_part = " ".join(desc_part.split()).strip(" -|:")
            if not desc_part:
                desc_part = "LANCAMENTO BANCARIO"

            # Check next line for additional details (e.g., Razão Social or CNPJ on line + 1)
            extra_details = ""
            if idx + 1 < len(lines):
                next_line = lines[idx + 1]
                if not self.DATE_RE.match(next_line) and not any(term in next_line.upper() for term in ["TOTAL", "SALDO"]):
                    if len(next_line) < 80:
                        extra_details = next_line

            full_desc = f"{desc_part} {extra_details}".strip()
            cpf_cnpj_in_line = extract_cpf_cnpj(full_desc)
            counterparty = extract_counterparty(full_desc)

            # Extract document number if present
            doc_match = re.search(r"\bDOC[:\s]*(\d+)\b|\bNF[:\s]*(\d+)\b|\bAUT[:\s]*(\d+)\b", full_desc, re.IGNORECASE)
            doc_number = (doc_match.group(1) or doc_match.group(2) or doc_match.group(3)) if doc_match else ""

            # Classify transaction type
            trans_type = "RECEBIMENTO" if amount > 0 else "PAGAMENTO"
            if "TARIFA" in full_desc.upper() or "TAR " in full_desc.upper():
                trans_type = "TARIFA"
            elif "RENDIMENTO" in full_desc.upper() or "JUROS" in full_desc.upper():
                trans_type = "RENDIMENTO"
            elif "TRANSF" in full_desc.upper() or "TED" in full_desc.upper() or "PIX" in full_desc.upper():
                trans_type = "TRANSFERENCIA"
            elif "DARF" in full_desc.upper() or "GPS" in full_desc.upper() or "TRIBUTO" in full_desc.upper():
                trans_type = "TRIBUTO"

            running_bal = clean_currency(raw_balance) if raw_balance else None

            transactions.append({
                "index": len(transactions) + 1,
                "date": date_str,
                "description": full_desc,
                "counterparty": counterparty,
                "cpf_cnpj": cpf_cnpj_in_line or "",
                "document": doc_number,
                "amount": str(amount),
                "type": trans_type,
                "balance": str(running_bal) if running_bal is not None else None,
                "raw_line": line
            })

        # Calculate totals
        total_inflows = sum((Decimal(t["amount"]) for t in transactions if Decimal(t["amount"]) > 0), Decimal("0.00"))
        total_outflows = sum((Decimal(t["amount"]) for t in transactions if Decimal(t["amount"]) < 0), Decimal("0.00"))
        net_movement = total_inflows + total_outflows

        # If final balance wasn't explicitly extracted, compute it
        calculated_final = initial_balance + net_movement
        if not has_final_balance and transactions:
            final_balance = calculated_final

        return {
            "bank_name": bank_name,
            "company_name": company_name,
            "cnpj": cnpj or "N/D",
            "period": period,
            "initial_balance": str(initial_balance),
            "final_balance": str(final_balance),
            "calculated_final_balance": str(calculated_final),
            "total_inflows": str(total_inflows),
            "total_outflows": str(total_outflows),
            "net_movement": str(net_movement),
            "transaction_count": len(transactions),
            "transactions": transactions,
            "file_name": file_name
        }


def convert_statement_to_excel(parsed_statement: Dict[str, Any], output_path: Optional[str] = None) -> bytes:
    """
    Converts parsed bank statement into a professionally formatted Excel (.xlsx) file.
    Columns: Data | Lançamento | Razão Social | CNPJ/CPF | Documento | Valor (R$) | Saldo (R$)
    """
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Extrato Bancário"
    ws.views.sheetView[0].showGridLines = True

    # Color Palette: Corporate Navy / Slate
    navy_dark = "1B365D"
    blue_accent = "006699"
    gray_light = "F1F5F9"
    gray_border = "CBD5E1"
    green_text = "047857"
    red_text = "B91C1C"

    font_title = Font(name="Calibri", size=14, bold=True, color="FFFFFF")
    font_sub = Font(name="Calibri", size=10, bold=False, color="E2E8F0")
    font_header = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    font_data = Font(name="Calibri", size=10, color="0F172A")
    font_bold = Font(name="Calibri", size=10, bold=True, color="0F172A")
    font_pos = Font(name="Calibri", size=10, bold=True, color=green_text)
    font_neg = Font(name="Calibri", size=10, bold=True, color=red_text)

    fill_title = PatternFill(start_color=navy_dark, end_color=navy_dark, fill_type="solid")
    fill_header = PatternFill(start_color=blue_accent, end_color=blue_accent, fill_type="solid")
    fill_card = PatternFill(start_color=gray_light, end_color=gray_light, fill_type="solid")

    thin_border = Border(
        left=Side(style="thin", color=gray_border),
        right=Side(style="thin", color=gray_border),
        top=Side(style="thin", color=gray_border),
        bottom=Side(style="thin", color=gray_border)
    )

    # 1. Header Block
    ws.merge_cells("A1:G1")
    title_cell = ws["A1"]
    title_cell.value = f"CONCILIA AI · EXTRATO BANCÁRIO CONVERTIDO ({parsed_statement.get('bank_name', 'BANCO')})"
    title_cell.font = font_title
    title_cell.fill = fill_title
    title_cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 35

    ws.merge_cells("A2:G2")
    sub_cell = ws["A2"]
    sub_cell.value = f"Empresa: {parsed_statement.get('company_name', 'N/D')} | CNPJ: {parsed_statement.get('cnpj', 'N/D')} | Período: {parsed_statement.get('period', 'N/D')}"
    sub_cell.font = font_sub
    sub_cell.fill = fill_title
    sub_cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[2].height = 20

    # 2. KPI Summary Cards (Row 4 & 5)
    cards = [
        ("A", "B", "Saldo Inicial", Decimal(parsed_statement.get("initial_balance", "0.00"))),
        ("C", "C", "Total Entradas (+)", Decimal(parsed_statement.get("total_inflows", "0.00"))),
        ("D", "D", "Total Saídas (-)", Decimal(parsed_statement.get("total_outflows", "0.00"))),
        ("E", "E", "Movimentação Líquida", Decimal(parsed_statement.get("net_movement", "0.00"))),
        ("F", "G", "Saldo Final", Decimal(parsed_statement.get("final_balance", "0.00"))),
    ]

    for start_col, end_col, label, val in cards:
        c_label = ws[f"{start_col}4"]
        c_label.value = label
        c_label.font = Font(name="Calibri", size=9, bold=True, color="64748B")
        c_label.fill = fill_card
        c_label.alignment = Alignment(horizontal="center", vertical="center")
        if start_col != end_col:
            ws.merge_cells(f"{start_col}4:{end_col}4")

        c_val = ws[f"{start_col}5"]
        c_val.value = float(val)
        c_val.number_format = 'R$ #,##0.00;[Red]-R$ #,##0.00;"R$ 0,00"'
        c_val.font = Font(name="Calibri", size=11, bold=True, color="0F172A")
        c_val.fill = fill_card
        c_val.alignment = Alignment(horizontal="center", vertical="center")
        if start_col != end_col:
            ws.merge_cells(f"{start_col}5:{end_col}5")

    ws.row_dimensions[4].height = 18
    ws.row_dimensions[5].height = 24

    # 3. Table Column Headers (Row 7)
    headers = [
        ("A", "Data", 14),
        ("B", "Lançamento / Histórico", 38),
        ("C", "Razão Social / Contraparte", 30),
        ("D", "CNPJ / CPF", 18),
        ("E", "Documento", 14),
        ("F", "Valor (R$)", 18),
        ("G", "Saldo (R$)", 18),
    ]

    for col_letter, h_text, width in headers:
        cell = ws[f"{col_letter}7"]
        cell.value = h_text
        cell.font = font_header
        cell.fill = fill_header
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = thin_border
        ws.column_dimensions[col_letter].width = width

    ws.row_dimensions[7].height = 26

    # 4. Table Rows
    txs = parsed_statement.get("transactions", [])
    row_idx = 8
    running_bal = Decimal(parsed_statement.get("initial_balance", "0.00"))

    for tx in txs:
        val = Decimal(tx.get("amount", "0.00"))
        running_bal += val

        c_date = ws[f"A{row_idx}"]
        c_date.value = tx.get("date", "")
        c_date.font = font_data
        c_date.alignment = Alignment(horizontal="center", vertical="center")
        c_date.border = thin_border

        c_desc = ws[f"B{row_idx}"]
        c_desc.value = tx.get("description", "")
        c_desc.font = font_data
        c_desc.alignment = Alignment(horizontal="left", vertical="center")
        c_desc.border = thin_border

        c_corp = ws[f"C{row_idx}"]
        c_corp.value = tx.get("counterparty", "")
        c_corp.font = font_data
        c_corp.alignment = Alignment(horizontal="left", vertical="center")
        c_corp.border = thin_border

        c_cnpj = ws[f"D{row_idx}"]
        c_cnpj.value = tx.get("cpf_cnpj", "")
        c_cnpj.font = font_data
        c_cnpj.alignment = Alignment(horizontal="center", vertical="center")
        c_cnpj.border = thin_border

        c_doc = ws[f"E{row_idx}"]
        c_doc.value = tx.get("document", "")
        c_doc.font = font_data
        c_doc.alignment = Alignment(horizontal="center", vertical="center")
        c_doc.border = thin_border

        c_val = ws[f"F{row_idx}"]
        c_val.value = float(val)
        c_val.font = font_pos if val > 0 else font_neg
        c_val.number_format = 'R$ #,##0.00;[Red]-R$ #,##0.00;"R$ 0,00"'
        c_val.alignment = Alignment(horizontal="right", vertical="center")
        c_val.border = thin_border

        c_bal = ws[f"G{row_idx}"]
        reported_bal = tx.get("balance")
        bal_to_show = float(Decimal(reported_bal)) if reported_bal else float(running_bal)
        c_bal.value = bal_to_show
        c_bal.font = font_bold
        c_bal.number_format = 'R$ #,##0.00;[Red]-R$ #,##0.00;"R$ 0,00"'
        c_bal.alignment = Alignment(horizontal="right", vertical="center")
        c_bal.border = thin_border

        ws.row_dimensions[row_idx].height = 20
        row_idx += 1

    # 5. Totals Row
    ws.merge_cells(f"A{row_idx}:E{row_idx}")
    total_lbl = ws[f"A{row_idx}"]
    total_lbl.value = "TOTAL DAS MOVIMENTAÇÕES BANCÁRIAS"
    total_lbl.font = font_header
    total_lbl.fill = fill_title
    total_lbl.alignment = Alignment(horizontal="right", vertical="center")

    total_val = ws[f"F{row_idx}"]
    total_val.value = float(Decimal(parsed_statement.get("net_movement", "0.00")))
    total_val.font = font_header
    total_val.fill = fill_title
    total_val.number_format = 'R$ #,##0.00;[Red]-R$ #,##0.00;"R$ 0,00"'
    total_val.alignment = Alignment(horizontal="right", vertical="center")

    total_bal = ws[f"G{row_idx}"]
    total_bal.value = float(Decimal(parsed_statement.get("final_balance", "0.00")))
    total_bal.font = font_header
    total_bal.fill = fill_title
    total_bal.number_format = 'R$ #,##0.00;[Red]-R$ #,##0.00;"R$ 0,00"'
    total_bal.alignment = Alignment(horizontal="right", vertical="center")

    ws.row_dimensions[row_idx].height = 24

    # Save to path or memory
    if output_path:
        wb.save(output_path)
    
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()
