"""
CONCILIA AI - Motor de Extração e Normalização de Extratos Bancários
Suporte a PDF (Itaú, Bradesco, Santander, Banco do Brasil, Caixa, Inter, etc.) e Planilhas (Excel/CSV).
Gera dados estruturados e conversão direta para Excel formatado.
"""

import os
import re
import io
from decimal import Decimal
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

# Common patterns in Brazilian bank statements
CNPJ_PATTERN = re.compile(r"\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b")
CPF_PATTERN = re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b")
DATE_PATTERN = re.compile(r"\b(\d{2})[/.-](\d{2})(?:[/.-](\d{2,4}))?\b")
CURRENCY_PATTERN = re.compile(r"[-+]?\s*(?:R\$\s*)?(\d{1,3}(?:\.\d{3})*,\d{2}|\d+,\d{2}|\d+\.\d{2})\s*([DC\-])?", re.I)

def parse_bank_number(val: Any) -> Decimal:
    """Converts diverse bank representation strings into a clean Decimal."""
    if val is None or val == "":
        return Decimal("0.00")
    if isinstance(val, (int, float, Decimal)):
        return Decimal(str(val)).quantize(Decimal("0.01"))

    s = str(val).strip()
    is_neg = False
    if s.endswith("-") or s.startswith("-") or s.endswith("D") or s.endswith("d") or "DÉBITO" in s.upper():
        is_neg = True

    # Strip currency symbols and letters
    clean = re.sub(r"[^\d,\.]", "", s)
    if not clean:
        return Decimal("0.00")

    if "," in clean and "." in clean:
        if clean.rfind(",") > clean.rfind("."):
            # Brazilian format 1.234,56
            clean = clean.replace(".", "").replace(",", ".")
        else:
            # US format 1,234.56
            clean = clean.replace(",", "")
    elif "," in clean:
        clean = clean.replace(",", ".")

    try:
        dec = Decimal(clean).quantize(Decimal("0.01"))
        return -dec if is_neg else dec
    except Exception:
        return Decimal("0.00")


def clean_counterparty_name(history: str) -> str:
    """Extracts known business or person name from bank statement history string."""
    text = " " + history.upper() + " "
    # Remove common prefix noise
    text = re.sub(r"\b(?:PIX\s+(?:ENVIADO|RECEBIDO|TRANSF)|TED\s+(?:ENVIADA|RECEBIDA)|DOC\s+(?:ENVIADO|RECEBIDO)|PAGTO|PGTO|PAGO|PAGAMENTO|LIQ|LIQUIDACAO|RECEBIMENTO|REC|TRANSF|TRANSFERENCIA|BOLETO|TAR|TARIFA|SISBB|DEB|CRED)\b", " ", text)
    text = re.sub(r"\b(?:CHAVE|AG|CTA|CONTA|COMPROVANTE|DOC|AUT|AUTENTICACAO|TERMINAL|NRO|NUMERO|ORIGEM|DESTINO)\b[:\s]*[\w.-]+", " ", text)
    text = re.sub(r"\d{2}/\d{2}(?:/\d{2,4})?", " ", text)
    text = re.sub(r"\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}", " ", text)
    text = re.sub(r"\d{3}\.\d{3}\.\d{3}-\d{2}", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) >= 3 and not text.isdigit():
        return text[:60]
    return ""


def categorize_bank_transaction(history: str, amount: Decimal) -> str:
    """Categorizes the bank transaction for auditing and reporting."""
    h = history.upper()
    if any(k in h for k in [
        "RES/APL", "APLIC AUT", "RESG AUT", 
        "APLICACAO AUTOMATICA", "APLICAÇÃO AUTOMÁTICA", 
        "RESGATE AUTOMATICO", "RESGATE AUTOMÁTICO", 
        "APLIC AUT MAIS", "RES/APL APLIC"
    ]) and not any(k in h for k in ["REND", "JUROS", "IRRF", "IOF"]):
        return "APLICACAO_AUTOMATICA_INTERNA"
    if any(k in h for k in ["TARIFA", "TAR ", "PACOTE", "MENSALIDADE CONTA", "MANUT CONTA", "IOF"]):
        return "TARIFA_BANCARIA"
    if any(k in h for k in ["DARF", "GPS", "FGTS", "SIMPLES NACIONAL", "DAS ", "TRIBUT", "INSS", "ICMS", "ISS ", "IPTU", "IPVA", "TAXA"]):
        return "TRIBUTO"
    if any(k in h for k in ["APLIC", "RESG", "REND", "INVEST", "CDB", "LCI", "LCA", "POUPANCA"]):
        return "APLICACAO_RESGATE"
    if any(k in h for k in ["TRANSF", "TRANSFERENCIA", "ENTRE CONTAS", "MESMA TITULARIDADE", "REMANEJAMENTO"]):
        return "TRANSFERENCIA"
    if amount > 0:
        return "RECEBIMENTO_CLIENTE"
    else:
        return "PAGAMENTO_FORNECEDOR"


def extract_transactions_from_pdf(pdf_path: str) -> Dict[str, Any]:
    """
    Parses a Brazilian bank statement in PDF format using pdfplumber and layout analysis.
    Returns:
    {
        "bank_name": str,
        "company_name": str,
        "account_info": str,
        "period": str,
        "initial_balance": Decimal,
        "final_balance": Decimal,
        "transactions": List[Dict[str, Any]]
    }
    """
    text_pages: List[str] = []
    lines: List[str] = []

    # Attempt extraction via pdfplumber
    try:
        import pdfplumber
        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                t = page.extract_text(layout=True) or page.extract_text() or ""
                text_pages.append(t)
                for line in t.split("\n"):
                    if line.strip():
                        lines.append(line)
    except Exception:
        pass

    # Fallback extraction via pypdf if pdfplumber is unavailable or produced no text
    if not lines:
        try:
            from pypdf import PdfReader
            reader = PdfReader(pdf_path)
            for page in reader.pages:
                t = page.extract_text() or ""
                text_pages.append(t)
                for line in t.split("\n"):
                    if line.strip():
                        lines.append(line)
        except Exception:
            pass

    full_text = "\n".join(text_pages)

    # Detect Bank
    bank_name = "Banco Itaú"
    if "BRADESCO" in full_text.upper():
        bank_name = "Banco Bradesco"
    elif "SANTANDER" in full_text.upper():
        bank_name = "Banco Santander"
    elif "BANCO DO BRASIL" in full_text.upper() or "BB.COM.BR" in full_text.upper():
        bank_name = "Banco do Brasil"
    elif "CAIXA ECONOMICA" in full_text.upper() or "CEF" in full_text.upper():
        bank_name = "Caixa Econômica Federal"
    elif "BANCO INTER" in full_text.upper():
        bank_name = "Banco Inter"
    elif "SICOOB" in full_text.upper():
        bank_name = "Sicoob"
    elif "SICREDI" in full_text.upper():
        bank_name = "Sicredi"

    # Detect Company Name
    company_name = ""
    for line in lines[:25]:
        m_comp = re.search(r"(?i)(?:Razão Social|Nome|Cliente|Titular)[:\s]+([A-Z0-9\s.,&-]{4,60})", line)
        if m_comp:
            company_name = m_comp.group(1).strip()
            break
        if any(term in line.upper() for term in ["LTDA", "S.A.", "S/A", "EIRELI", "ME", "EPP"]):
            clean_l = re.sub(r"(?i)(?:Agência|Conta|Extrato|Período|Folha|Página|Data).*$", "", line).strip()
            if len(clean_l) > 4:
                company_name = clean_l
                break

    # Detect Account Info
    account_info = ""
    m_acc = re.search(r"(?i)(?:Ag[êe]ncia[:\s]*(\d+[-0-9]*))\s*(?:Conta|C/C)[:\s]*(\d+[-0-9]*)", full_text)
    if m_acc:
        account_info = f"Ag: {m_acc.group(1)} C/C: {m_acc.group(2)}"

    # Detect Period
    period = ""
    m_per = re.search(r"(\d{2}/\d{2}/\d{4})\s*(?:a|à|-|até)\s*(\d{2}/\d{2}/\d{4})", full_text)
    if m_per:
        period = f"{m_per.group(1)} a {m_per.group(2)}"

    # Detect Year default from period or current year
    default_year = str(datetime.now().year)
    if m_per:
        default_year = m_per.group(1).split("/")[-1]

    initial_balance = Decimal("0.00")
    final_balance = Decimal("0.00")
    has_initial = False
    has_final = False

    # Extract transactions
    transactions: List[Dict[str, Any]] = []
    running_balance = Decimal("0.00")

    for line in lines:
        upper = line.upper()

        # Check for Initial Balance line
        if ("SALDO ANTERIOR" in upper or "SALDO INICIAL" in upper or ("SALDO EM" in upper and not has_initial)):
            if not any(k in upper for k in ["LIMITE", "CHEQUE ESPECIAL", "LIS", "TOTAL COM"]):
                nums = CURRENCY_PATTERN.findall(line)
                if nums:
                    raw_num, indicator = nums[-1][0], nums[-1][1]
                    is_neg = False
                    if raw_num.startswith("-") or raw_num.endswith("-") or indicator == "-" or "NEGATIVO" in upper:
                        is_neg = True
                    val = parse_bank_number(raw_num)
                    val = -abs(val) if is_neg else abs(val)
                    initial_balance = val
                    running_balance = val
                    has_initial = True
                    continue

        # Check for Final Balance line (must ignore lines with credit limits / LIS)
        if ("SALDO FINAL" in upper or "SALDO ATUAL" in upper or "SALDO DISPONIVEL" in upper or "SALDO TOTAL" in upper or "SALDO EM" in upper) and not any(k in upper for k in ["COM LIMITE", "LIMITE", "CHEQUE ESPECIAL", "LIS", "TOTAL COM"]):
            nums = CURRENCY_PATTERN.findall(line)
            if nums:
                raw_num, indicator = nums[-1][0], nums[-1][1]
                is_neg = False
                if raw_num.startswith("-") or raw_num.endswith("-") or indicator == "-" or "NEGATIVO" in upper:
                    is_neg = True
                val = parse_bank_number(raw_num)
                val = -abs(val) if is_neg else abs(val)
                final_balance = val
                has_final = True

        # Parse transaction line: Date at start
        m_date = re.match(r"^\s*(\d{2})[/.-](\d{2})(?:[/.-](\d{2,4}))?", line)
        if not m_date:
            continue

        day, month, yr = m_date.groups()
        year = yr if yr else default_year
        if len(year) == 2:
            year = "20" + year
        date_iso = f"{year}-{month.zfill(2)}-{day.zfill(2)}"
        date_formatted = f"{day.zfill(2)}/{month.zfill(2)}/{year}"

        # Find currency amounts in line
        # Line layout in bank statements typically: [Date] [History / Desc] [Value] [Balance (optional)]
        amounts_matches = list(CURRENCY_PATTERN.finditer(line))
        if not amounts_matches:
            continue

        # Remove date from line start
        rest = line[m_date.end():].strip()

        # Extract values
        # If two amounts are found at end, last is balance, penultimate is transaction value
        if len(amounts_matches) >= 2:
            amt_match = amounts_matches[-2]
            bal_match = amounts_matches[-1]
            raw_amt_str = line[amt_match.start():amt_match.end()]
            raw_bal_str = line[bal_match.start():bal_match.end()]

            # Determine sign: check if '-' or 'D' follows or is adjacent
            is_outflow = False
            after_amt = line[amt_match.end():bal_match.start()].strip()
            if "-" in raw_amt_str or "-" in after_amt or re.search(r"\b(D|DEB|DEBITO)\b", after_amt, re.I):
                is_outflow = True
            elif "C" in after_amt or "+" in after_amt or re.search(r"\b(C|CRED|CREDITO)\b", after_amt, re.I):
                is_outflow = False
            else:
                # Context heuristic based on keywords
                hist_cand = line[m_date.end():amt_match.start()].upper()
                if any(w in hist_cand for w in ["PAG", "TAR", "DEB", "DARF", "SAQUE", "BOLETO", "COMPRA"]):
                    is_outflow = True

            amt_val = abs(parse_bank_number(amt_match.group(1)))
            signed_amt = -amt_val if is_outflow else amt_val
            bal_val = parse_bank_number(raw_bal_str)
            running_balance = bal_val

            hist_text = line[m_date.end():amt_match.start()].strip()
        else:
            amt_match = amounts_matches[-1]
            raw_amt_str = line[amt_match.start():amt_match.end()]
            is_outflow = False
            after_amt = line[amt_match.end():].strip()
            if "-" in raw_amt_str or "-" in after_amt or re.search(r"\b(D|DEB|DEBITO)\b", after_amt, re.I):
                is_outflow = True
            elif "C" in after_amt or "+" in after_amt or re.search(r"\b(C|CRED|CREDITO)\b", after_amt, re.I):
                is_outflow = False
            else:
                hist_cand = line[m_date.end():amt_match.start()].upper()
                if any(w in hist_cand for w in ["PAG", "TAR", "DEB", "DARF", "SAQUE", "BOLETO", "COMPRA"]):
                    is_outflow = True

            amt_val = abs(parse_bank_number(amt_match.group(1)))
            signed_amt = -amt_val if is_outflow else amt_val
            running_balance += signed_amt
            bal_val = running_balance
            hist_text = line[m_date.end():amt_match.start()].strip()

        # Clean up history string
        hist_text = re.sub(r"\s+", " ", hist_text).strip()
        if not hist_text:
            hist_text = "Lançamento Bancário"

        # Search for CNPJ / CPF in line
        m_cnpj = CNPJ_PATTERN.search(line)
        m_cpf = CPF_PATTERN.search(line)
        doc_tax = m_cnpj.group(0) if m_cnpj else (m_cpf.group(0) if m_cpf else "")

        counterparty = clean_counterparty_name(hist_text)
        cat = categorize_bank_transaction(hist_text, signed_amt)

        transactions.append({
            "trans_date": date_iso,
            "trans_date_br": date_formatted,
            "history": hist_text,
            "counterparty": counterparty,
            "cnpj_cpf": doc_tax,
            "amount": signed_amt,
            "balance": bal_val,
            "category": cat
        })

    if transactions and (not has_final or final_balance == Decimal("0.00")):
        final_balance = transactions[-1]["balance"]

    return {
        "bank_name": bank_name,
        "company_name": company_name or "EMPRESA NÃO IDENTIFICADA",
        "account_info": account_info or "Conta Corrente",
        "period": period or f"{default_year}",
        "initial_balance": initial_balance,
        "final_balance": final_balance,
        "transactions": transactions
    }


def extract_transactions_from_spreadsheet(file_path: str) -> Dict[str, Any]:
    """Reads Excel (.xlsx, .xls) or CSV bank statement."""
    import pandas as pd
    from app.engine.parser import universal_read_spreadsheet, parse_currency

    df = universal_read_spreadsheet(file_path)
    # Search for header row
    header_idx = 0
    date_col = -1
    hist_col = -1
    val_col = -1
    bal_col = -1
    counterparty_col = -1
    cnpj_col = -1

    for idx in range(min(15, len(df))):
        row = [str(x).upper().strip() for x in df.iloc[idx].values if pd.notna(x)]
        text = " ".join(row)
        if any(w in text for w in ["DATA", "DT"]) and any(w in text for w in ["HISTORICO", "DESCRICAO", "LANCAMENTO", "MOVIMENTO"]):
            header_idx = idx
            for col_i, cell in enumerate(df.iloc[idx].values):
                s = str(cell).upper().strip()
                if any(w in s for w in ["DATA", "DT"]):
                    date_col = col_i
                elif any(w in s for w in ["HISTORICO", "DESCRICAO", "LANCAMENTO", "MOVIMENTO"]):
                    hist_col = col_i
                elif any(w in s for w in ["VALOR", "VALOR (R$)", "VALOR R$", "VLR"]):
                    val_col = col_i
                elif any(w in s for w in ["SALDO", "SALDO (R$)", "SALDO R$"]):
                    bal_col = col_i
                elif any(w in s for w in ["RAZAO SOCIAL", "RAZÃO SOCIAL", "FAVORECIDO", "CONTRAPARTE", "CLIENTE/FORNECEDOR"]):
                    counterparty_col = col_i
                elif any(w in s for w in ["CNPJ", "CPF", "CNPJ/CPF", "DOCUMENTO"]):
                    cnpj_col = col_i
            break

    if date_col == -1 or hist_col == -1 or val_col == -1:
        # Fallback to positional 0, 1, 2
        date_col = 0
        hist_col = 1
        val_col = 2
        bal_col = 3 if df.shape[1] > 3 else -1

    transactions: List[Dict[str, Any]] = []
    running_bal = Decimal("0.00")
    initial_bal = Decimal("0.00")

    for r in range(header_idx + 1, len(df)):
        row = df.iloc[r]
        raw_date = row.iloc[date_col] if date_col < len(row) else None
        raw_hist = row.iloc[hist_col] if hist_col < len(row) else None
        raw_val = row.iloc[val_col] if val_col < len(row) else None
        raw_bal = row.iloc[bal_col] if bal_col != -1 and bal_col < len(row) else None

        if pd.isna(raw_date) and pd.isna(raw_hist) and pd.isna(raw_val):
            continue

        date_str = str(raw_date).strip() if pd.notna(raw_date) else ""
        hist_str = str(raw_hist).strip() if pd.notna(raw_hist) else ""
        val = parse_bank_number(raw_val)

        if "SALDO ANTERIOR" in hist_str.upper() or "SALDO INICIAL" in hist_str.upper():
            initial_bal = val
            running_bal = val
            continue

        if not date_str or val == Decimal("0.00"):
            continue

        # Date formatting
        date_iso = date_str
        date_br = date_str
        m_d = DATE_PATTERN.search(date_str)
        if m_d:
            day, month, yr = m_d.groups()
            year = yr or str(datetime.now().year)
            if len(year) == 2:
                year = "20" + year
            date_iso = f"{year}-{month.zfill(2)}-{day.zfill(2)}"
            date_br = f"{day.zfill(2)}/{month.zfill(2)}/{year}"

        bal = parse_bank_number(raw_bal) if raw_bal is not None and pd.notna(raw_bal) else (running_bal + val)
        running_bal = bal

        cp = ""
        if counterparty_col != -1 and counterparty_col < len(row) and pd.notna(row.iloc[counterparty_col]):
            cp = str(row.iloc[counterparty_col]).strip()
        if not cp:
            cp = clean_counterparty_name(hist_str)

        cnpj_cpf = ""
        if cnpj_col != -1 and cnpj_col < len(row) and pd.notna(row.iloc[cnpj_col]):
            cnpj_cpf = str(row.iloc[cnpj_col]).strip()
        else:
            m_tax = CNPJ_PATTERN.search(hist_str) or CPF_PATTERN.search(hist_str)
            if m_tax:
                cnpj_cpf = m_tax.group(0)

        transactions.append({
            "trans_date": date_iso,
            "trans_date_br": date_br,
            "history": hist_str,
            "counterparty": cp,
            "cnpj_cpf": cnpj_cpf,
            "amount": val,
            "balance": bal,
            "category": categorize_bank_transaction(hist_str, val)
        })

    final_bal = transactions[-1]["balance"] if transactions else initial_bal

    return {
        "bank_name": "Extrato Importado",
        "company_name": "EMPRESA CONCILIA",
        "account_info": "Conta Bancária",
        "period": f"{datetime.now().year}",
        "initial_balance": initial_bal,
        "final_balance": final_bal,
        "transactions": transactions
    }


def parse_bank_statement_file(file_path: str) -> Dict[str, Any]:
    """Universal parser for bank statements supporting PDF, XLSX, XLS, CSV."""
    suffix = Path(file_path).suffix.lower()
    if suffix == ".pdf":
        return extract_transactions_from_pdf(file_path)
    else:
        return extract_transactions_from_spreadsheet(file_path)


def convert_bank_statement_to_excel(
    parsed_statement: Dict[str, Any],
    output_path: str
) -> str:
    """
    Generates a beautifully formatted Excel workbook from parsed bank statement,
    with exact columns: Data, Lançamento, Razão Social, CNPJ/CPF, Valor (R$), Saldo (R$).
    """
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Extrato Bancário"

    # Header styling
    dark_navy = "1B365D"
    font_title = Font(name="Calibri", size=14, bold=True, color="1B365D")
    font_subtitle = Font(name="Calibri", size=10, italic=True, color="555555")
    font_header = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    fill_header = PatternFill(start_color=dark_navy, end_color=dark_navy, fill_type="solid")

    font_data = Font(name="Calibri", size=10)
    font_pos = Font(name="Calibri", size=10, bold=True, color="1B7A43") # Green
    font_neg = Font(name="Calibri", size=10, bold=True, color="B3261E") # Red

    border_thin = Border(
        left=Side(style="thin", color="E0E0E0"),
        right=Side(style="thin", color="E0E0E0"),
        top=Side(style="thin", color="E0E0E0"),
        bottom=Side(style="thin", color="E0E0E0")
    )
    fill_zebra = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")

    # Metadata Block
    ws.cell(row=1, column=1, value=f"{parsed_statement.get('bank_name', 'Extrato Bancário')} — {parsed_statement.get('company_name', 'Empresa')}").font = font_title
    ws.cell(row=2, column=1, value=f"Período: {parsed_statement.get('period', '-')} | Conta: {parsed_statement.get('account_info', '-')}").font = font_subtitle
    ws.cell(row=3, column=1, value=f"Saldo Inicial: R$ {parsed_statement.get('initial_balance', Decimal('0.00')):,.2f} | Saldo Final: R$ {parsed_statement.get('final_balance', Decimal('0.00')):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")).font = font_subtitle

    headers = [
        "Data",
        "Lançamento",
        "Razão Social",
        "CNPJ/CPF",
        "Valor (R$)",
        "Saldo (R$)"
    ]

    header_row = 5
    for col_idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=header_row, column=col_idx, value=h)
        cell.font = font_header
        cell.fill = fill_header
        cell.alignment = Alignment(horizontal="center" if col_idx in (1, 4) else ("right" if col_idx in (5, 6) else "left"), vertical="center")

    current_row = header_row + 1
    for t in parsed_statement.get("transactions", []):
        dt = t.get("trans_date_br") or t.get("trans_date")
        hist = t.get("history", "")
        cp = t.get("counterparty", "")
        tax = t.get("cnpj_cpf", "")
        val = float(t.get("amount", 0.0))
        bal = float(t.get("balance", 0.0))

        c1 = ws.cell(row=current_row, column=1, value=dt)
        c2 = ws.cell(row=current_row, column=2, value=hist)
        c3 = ws.cell(row=current_row, column=3, value=cp)
        c4 = ws.cell(row=current_row, column=4, value=tax)
        c5 = ws.cell(row=current_row, column=5, value=val)
        c6 = ws.cell(row=current_row, column=6, value=bal)

        # Alignments & formatting
        c1.alignment = Alignment(horizontal="center", vertical="center")
        c2.alignment = Alignment(horizontal="left", vertical="center")
        c3.alignment = Alignment(horizontal="left", vertical="center")
        c4.alignment = Alignment(horizontal="center", vertical="center")
        c5.alignment = Alignment(horizontal="right", vertical="center")
        c6.alignment = Alignment(horizontal="right", vertical="center")

        c1.font = font_data
        c2.font = font_data
        c3.font = font_data
        c4.font = font_data
        c5.font = font_pos if val >= 0 else font_neg
        c6.font = font_data

        c5.number_format = 'R$ #,##0.00;[Red]R$ -#,##0.00'
        c6.number_format = 'R$ #,##0.00;[Red]R$ -#,##0.00'

        for c in (c1, c2, c3, c4, c5, c6):
            c.border = border_thin
            if current_row % 2 == 0:
                c.fill = fill_zebra

        current_row += 1

    # Auto-adjust column widths
    ws.column_dimensions["A"].width = 14
    ws.column_dimensions["B"].width = 45
    ws.column_dimensions["C"].width = 30
    ws.column_dimensions["D"].width = 22
    ws.column_dimensions["E"].width = 18
    ws.column_dimensions["F"].width = 18

    wb.save(output_path)
    return output_path
