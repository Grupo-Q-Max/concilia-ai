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
CURRENCY_PATTERN = re.compile(r"[-+]?\s*(?:R\$\s*)?(\d{1,3}(?:\.\d{3})*,\d{2}|\d+,\d{2}|\d+\.\d{2})\s*([DC\-])?(?![\w,.])", re.I)


def _match_is_negative(m) -> bool:
    """Sign of a CURRENCY_PATTERN match: explicit leading '-' or trailing '-'/'D' only."""
    raw = m.group(0).strip()
    suffix = (m.group(2) or "").upper()
    return raw.startswith("-") or suffix in ("-", "D")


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


_RAPID_OCR_ENGINE = None


def _ocr_pdf_to_lines(pdf_path: str, dpi: int = 250) -> List[str]:
    """
    Renders PDF pages via pypdfium2 and extracts table-aligned text lines using RapidOCR (ONNX).
    Handles vector-outlined PDFs (e.g. Itaú BBA) and scanned image PDFs without external OS binaries.
    """
    global _RAPID_OCR_ENGINE
    try:
        import numpy as np
        import pypdfium2 as pdfium
        try:
            from rapidocr import RapidOCR
        except ImportError:
            from rapidocr_onnxruntime import RapidOCR
    except Exception as exc:
        print(f"[CONCILIA AI] OCR import warning: {type(exc).__name__}: {exc}", flush=True)
        return []

    if _RAPID_OCR_ENGINE is None:
        _RAPID_OCR_ENGINE = RapidOCR()

    out_lines: List[str] = []
    scale = dpi / 72.0
    doc = pdfium.PdfDocument(pdf_path)
    try:
        for page_idx in range(len(doc)):
            page = doc[page_idx]
            try:
                bitmap = page.render(scale=scale)
                pil_img = bitmap.to_pil()
                img_np = np.asarray(pil_img.convert("RGB"))[:, :, ::-1].copy()
            finally:
                page.close()

            ocr_out = _RAPID_OCR_ENGINE(img_np)
            raw_items = []
            if hasattr(ocr_out, "boxes"):
                if ocr_out.boxes is not None and ocr_out.txts:
                    raw_items = list(zip(ocr_out.boxes, ocr_out.txts))
            elif isinstance(ocr_out, tuple):
                res_list = ocr_out[0]
                if res_list:
                    raw_items = [(item[0], item[1]) for item in res_list]
            if not raw_items:
                continue

            # Collect (y_center, x_left, height, text) for each OCR box
            boxes: List[Tuple[float, float, float, str]] = []
            for pts, raw_txt in raw_items:
                text = str(raw_txt or "").strip().replace("−", "-").replace("–", "-")
                if not text:
                    continue
                ys = [float(p[1]) for p in pts]
                xs = [float(p[0]) for p in pts]
                y_mid = (min(ys) + max(ys)) / 2.0
                h = max(10.0, max(ys) - min(ys))
                boxes.append((y_mid, min(xs), h, text))

            if not boxes:
                continue

            # Sort top-to-bottom, then cluster into visual rows
            boxes.sort(key=lambda b: (b[0], b[1]))
            rows: List[List[Tuple[float, float, float, str]]] = []
            for box in boxes:
                if not rows:
                    rows.append([box])
                    continue
                cur_row = rows[-1]
                avg_y = sum(b[0] for b in cur_row) / len(cur_row)
                avg_h = sum(b[2] for b in cur_row) / len(cur_row)
                if abs(box[0] - avg_y) <= max(10.0, avg_h * 0.65):
                    cur_row.append(box)
                else:
                    rows.append([box])

            for row in rows:
                row.sort(key=lambda b: b[1])
                line_text = " ".join(b[3] for b in row).strip()
                if line_text:
                    out_lines.append(line_text)
    finally:
        doc.close()

    return out_lines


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
    if len(full_text.strip()) < 30:
        # Fallback automático com OCR para PDFs com fonte em curvas vetoriais (ex.: Itaú BBA) ou escaneados
        ocr_lines = _ocr_pdf_to_lines(pdf_path)
        if ocr_lines:
            lines = ocr_lines
            full_text = "\n".join(ocr_lines)

    if len(full_text.strip()) < 30:
        raise ValueError(
            "Este PDF parece ser uma imagem escaneada ilegível (sem texto selecionável). "
            "Solicite o extrato PDF original gerado pelo Internet Banking ou envie em Excel/CSV."
        )

    # Detect Bank (prioritize header lines so a counterparty name like "BANCO DO BRASIL" inside a PIX/TED doesn't hijack an Itaú statement)
    header_upper = "\n".join(lines[:20]).upper()
    full_upper = full_text.upper()

    def _detect_bank(text_u: str) -> Optional[str]:
        if "STONE" in text_u and ("EXTRATO DE CONTA CORRENTE" in text_u or "RESERVA STONE" in text_u or "STONE.COM.BR" in text_u):
            return "Stone"
        if "ITAÚ" in text_u or "ITAU" in text_u or "APLIC AUT MAIS" in text_u:
            return "Banco Itaú"
        if "BRADESCO" in text_u:
            return "Banco Bradesco"
        if "SANTANDER" in text_u:
            return "Banco Santander"
        if "BANCO DO BRASIL" in text_u or "BB.COM.BR" in text_u:
            return "Banco do Brasil"
        if "CAIXA ECONOMICA" in text_u or "CAIXA ECONÔMICA" in text_u or "CEF" in text_u:
            return "Caixa Econômica Federal"
        if "BANCO INTER" in text_u:
            return "Banco Inter"
        if "SICOOB" in text_u:
            return "Sicoob"
        if "SICREDI" in text_u:
            return "Sicredi"
        if "STONE" in text_u:
            return "Stone"
        return None

    bank_name = _detect_bank(header_upper) or _detect_bank(full_upper) or "Banco Itaú"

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
    m_per = re.search(r"(\d{2}/\d{2}/\d{2,4})\s*(?:a|à|-|até)\s*(\d{2}/\d{2}/\d{2,4})", full_text)
    if m_per:
        period = f"{m_per.group(1)} a {m_per.group(2)}"

    # Detect Year default from period or current year
    default_year = str(datetime.now().year)
    if m_per:
        yr_part = m_per.group(1).split("/")[-1]
        default_year = ("20" + yr_part) if len(yr_part) == 2 else yr_part

    initial_balance = Decimal("0.00")
    final_balance = Decimal("0.00")
    has_initial = False
    has_final = False

    # Detect whether this statement already prints explicit '-' signs on debit values.
    # When it does (e.g. Itaú/Santander), positive numbers without '-' MUST remain positive
    # (never overridden by keyword heuristics like 'BOLETO RECEBIDO' or 'REND PAGO').
    pdf_has_explicit_minus = False
    for raw_l in lines:
        if re.match(r"^\s*\d{2}[/.-]\d{2}(?:[/.-]\d{2,4})?\b", raw_l):
            if any(_match_is_negative(m) for m in CURRENCY_PATTERN.finditer(raw_l)):
                pdf_has_explicit_minus = True
                break

    def _is_orphan_desc_line(candidate: str) -> bool:
        """True for wrapped description text (no leading date, no currency, not a header/footer/balance line)."""
        s = candidate.strip()
        if not s or len(s) < 2:
            return False
        if re.match(r"^\s*\d{2}[/.-]\d{2}(?:[/.-]\d{2,4})?\b", s):
            return False
        if CURRENCY_PATTERN.search(s):
            return False
        su = s.upper()
        for a_, b_ in (("Í", "I"), ("Ã", "A"), ("Ç", "C"), ("Ó", "O"), ("Â", "A"), ("É", "E")):
            su = su.replace(a_, b_)
        skip_starts = (
            "DATA ", "LANCAMENTOS", "SALDO", "PAGINA", "FOLHA", "EXTRATO", "PERIODO",
            "AGENCIA", "CONTA", "RAZAO SOCIAL", "CNPJ", "CPF", "TOTAL", "ATUALIZACAO",
            "ESTE MATERIAL", "CENTRAL DE ATENDIMENTO", "OUVIDORIA", "SAC ",
        )
        if any(su.startswith(p) for p in skip_starts):
            return False
        return bool(re.search(r"[A-Z]", su))

    def _infer_outflow(raw_amt: str, after_amt: str, hist_cand_u: str) -> bool:
        if "-" in raw_amt or "-" in after_amt or re.search(r"\b(D|DEB|DEBITO)\b", after_amt, re.I):
            return True
        if "C" in after_amt or "+" in after_amt or re.search(r"\b(C|CRED|CREDITO)\b", after_amt, re.I):
            return False
        # Explicit TIPO column (e.g. Stone: "Saída" / "Entrada") overrides missing OCR minus sign
        if re.match(r"^(?:SA[IÍ]DA)\b", hist_cand_u):
            return True
        if re.match(r"^ENTRADA\b", hist_cand_u):
            return False
        # If the statement uses explicit '-' on debits, an unsigned number is a credit (+)
        if pdf_has_explicit_minus:
            return False
        # Fallback keyword heuristic only for statements without explicit signs
        inflow_kw = (
            "RECEBID", "RECEBIMENTO", "CREDITO", "RENDIMENTO", "REND PAGO",
            "DEPOSITO", "RESGATE", "RES APLIC", "ESTORNO", "DEVOLUC",
        )
        if any(w in hist_cand_u for w in inflow_kw):
            return False
        outflow_kw = ("PAGAMENTO", "PAGTO", "PGTO", "TAR/", "TAR ", "TARIFA", "DEB ", "DEBITO", "DARF", "SAQUE", "BOLETO PAGO", "COMPRA")
        return any(w in hist_cand_u for w in outflow_kw)

    # Extract transactions
    transactions: List[Dict[str, Any]] = []
    running_balance = Decimal("0.00")
    reported_daily: Dict[str, Decimal] = {}
    header_total: Optional[Decimal] = None
    consumed_desc_indices = set()

    for line_idx, line in enumerate(lines):
        upper = line.upper()

        m_head = re.match(r"^\s*(\d{2})[/.-](\d{2})(?:[/.-](\d{2,4}))?\s*(.*)$", line)
        rest_upper = (m_head.group(4) if m_head else line).upper().strip()
        for a_, b_ in (("Í", "I"), ("Ã", "A"), ("Ç", "C"), ("Ó", "O")):
            rest_upper = rest_upper.replace(a_, b_)

        # Totalizer rows (SALDO ANTERIOR, SALDO TOTAL DISPONIVEL DIA, SALDO MOVIMENTACAO CONTA,
        # SALDO APLIC. AUT. ...) never move the balance: they are not transactions.
        if rest_upper.startswith("SALDO") or (not m_head and ("SALDO ANTERIOR" in upper or "SALDO INICIAL" in upper)):
            nums = list(CURRENCY_PATTERN.finditer(line))
            if not nums:
                continue
            last = nums[-1]
            val = abs(parse_bank_number(last.group(1)))
            val = -val if _match_is_negative(last) else val
            if "SALDO ANTERIOR" in rest_upper or "SALDO INICIAL" in rest_upper:
                if not has_initial:
                    initial_balance = val
                    running_balance = val
                    has_initial = True
            elif "TOTAL DISPONIVEL" in rest_upper and m_head:
                d_, m_, y_ = m_head.group(1), m_head.group(2), m_head.group(3) or default_year
                if len(y_) == 2:
                    y_ = "20" + y_
                reported_daily[f"{y_}-{m_}-{d_}"] = val
            continue

        # Header "Saldo total" (no date): informational only, may include postings after the period
        if not m_head and "SALDO TOTAL" in upper:
            nums = list(CURRENCY_PATTERN.finditer(line))
            if nums:
                header_total = parse_bank_number(nums[-1].group(1))
            continue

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
        prev_running = running_balance

        # Find currency amounts in line
        # Line layout in bank statements typically: [Date] [History / Desc] [Value] [Balance (optional)]
        amounts_matches = list(CURRENCY_PATTERN.finditer(line))
        if not amounts_matches:
            continue

        # Extract values
        # If two amounts are found at end, last is balance, penultimate is transaction value
        if len(amounts_matches) >= 2:
            amt_match = amounts_matches[-2]
            bal_match = amounts_matches[-1]
            raw_amt_str = line[amt_match.start():amt_match.end()]
            raw_bal_str = line[bal_match.start():bal_match.end()]
            after_amt = line[amt_match.end():bal_match.start()].strip()
            hist_text = line[m_date.end():amt_match.start()].strip()
        else:
            amt_match = amounts_matches[-1]
            bal_match = None
            raw_amt_str = line[amt_match.start():amt_match.end()]
            raw_bal_str = None
            after_amt = line[amt_match.end():].strip()
            hist_text = line[m_date.end():amt_match.start()].strip()

        # Reassemble wrapped PDF table descriptions (e.g. "RENDIMENTOS REND PAGO APLIC" on line_idx-1
        # and "AUT MAIS" on line_idx+1, or Stone where line_idx has "Saída" and line_idx-1 has counterparty).
        hist_text = re.sub(r"\s+", " ", hist_text).strip()
        is_type_only = hist_text.upper() in ("SAÍDA", "SAIDA", "ENTRADA")
        if not hist_text or is_type_only:
            parts: List[str] = [hist_text] if is_type_only else []
            if line_idx > 0 and (line_idx - 1) not in consumed_desc_indices and _is_orphan_desc_line(lines[line_idx - 1]):
                parts.append(lines[line_idx - 1].strip())
                consumed_desc_indices.add(line_idx - 1)
            if line_idx + 1 < len(lines) and (line_idx + 1) not in consumed_desc_indices and _is_orphan_desc_line(lines[line_idx + 1]):
                # Only attach the next line if the line after it is NOT another empty-history transaction that owns it
                next_is_owned_by_following = (
                    line_idx + 2 < len(lines)
                    and bool(re.match(r"^\s*\d{2}[/.-]\d{2}(?:[/.-]\d{2,4})?\s+(?:(?:Sa[ií]da|Entrada)\s+)?[-+]?(?:R\$\s*)?\d", lines[line_idx + 2], re.I))
                )
                if not next_is_owned_by_following:
                    parts.append(lines[line_idx + 1].strip())
                    consumed_desc_indices.add(line_idx + 1)
            hist_text = re.sub(r"\s+", " ", " ".join(parts)).strip()
        else:
            # Also attach a single wrapped continuation line right below when it isn't claimed by the next row
            if line_idx + 1 < len(lines) and (line_idx + 1) not in consumed_desc_indices and _is_orphan_desc_line(lines[line_idx + 1]):
                next_is_owned_by_following = (
                    line_idx + 2 < len(lines)
                    and bool(re.match(r"^\s*\d{2}[/.-]\d{2}(?:[/.-]\d{2,4})?\s+(?:(?:Sa[ií]da|Entrada)\s+)?[-+]?(?:R\$\s*)?\d", lines[line_idx + 2], re.I))
                )
                if not next_is_owned_by_following:
                    hist_text = re.sub(r"\s+", " ", f"{hist_text} {lines[line_idx + 1].strip()}").strip()
                    consumed_desc_indices.add(line_idx + 1)

        if not hist_text:
            hist_text = "Lançamento Bancário"

        is_outflow = _infer_outflow(raw_amt_str, after_amt, hist_text.upper())
        amt_val = abs(parse_bank_number(amt_match.group(1)))
        signed_amt = -amt_val if is_outflow else amt_val

        if bal_match is not None and raw_bal_str is not None:
            bal_val = parse_bank_number(raw_bal_str)
            running_balance = bal_val
        else:
            running_balance += signed_amt
            bal_val = running_balance

        # Search for CNPJ / CPF in line
        m_cnpj = CNPJ_PATTERN.search(line)
        m_cpf = CPF_PATTERN.search(line)
        doc_tax = m_cnpj.group(0) if m_cnpj else (m_cpf.group(0) if m_cpf else "")

        counterparty = clean_counterparty_name(hist_text)
        cat = categorize_bank_transaction(hist_text, signed_amt)
        internal = cat == "APLICACAO_AUTOMATICA_INTERNA"
        if internal:
            # Movimento interno conta <-> aplicação automática: não altera o saldo total
            running_balance = prev_running
            bal_val = prev_running

        transactions.append({
            "trans_date": date_iso,
            "trans_date_br": date_formatted,
            "history": hist_text,
            "counterparty": counterparty,
            "cnpj_cpf": doc_tax,
            "amount": signed_amt,
            "balance": bal_val,
            "category": cat,
            "internal": internal,
            "_printed_balance": bal_match is not None and raw_bal_str is not None,
        })

    # Detect reverse-chronological statements (e.g. Stone, Nubank) using printed running balances.
    printed_non_internal = [tx for tx in transactions if tx.get("_printed_balance") and not tx.get("internal")]
    forward_hits = 0
    reverse_hits = 0
    for idx_p in range(len(printed_non_internal) - 1):
        a_tx = printed_non_internal[idx_p]
        b_tx = printed_non_internal[idx_p + 1]
        if a_tx["balance"] + b_tx["amount"] == b_tx["balance"]:
            forward_hits += 1
        if b_tx["balance"] + a_tx["amount"] == a_tx["balance"]:
            reverse_hits += 1
    if reverse_hits > forward_hits and reverse_hits >= 1:
        transactions.reverse()

    # If the statement has verified per-row printed balances and no explicit "SALDO ANTERIOR" line
    # (e.g. Stone), derive exact initial balance from the oldest row and refresh daily/final balances.
    last_printed_balance = None
    if (forward_hits + reverse_hits) >= 1 and transactions:
        if not has_initial and transactions[0].get("_printed_balance"):
            first_tx = transactions[0]
            first_delta = Decimal("0.00") if first_tx.get("internal") else first_tx["amount"]
            initial_balance = first_tx["balance"] - first_delta
            has_initial = True
        for tx in transactions:
            if tx.get("_printed_balance"):
                reported_daily[tx["trans_date"]] = tx["balance"]
                last_printed_balance = tx["balance"]

    for tx in transactions:
        tx.pop("_printed_balance", None)

    reported_final = last_printed_balance
    if reported_final is None and reported_daily:
        reported_final = reported_daily[max(reported_daily)]
    if transactions or has_initial:
        # Saldo final = saldo inicial + movimentação real (sem totalizadores nem movimentos internos)
        final_balance = transactions[-1]["balance"] if transactions else initial_balance

    return {
        "bank_name": bank_name,
        "company_name": company_name or "EMPRESA NÃO IDENTIFICADA",
        "account_info": account_info or "Conta Corrente",
        "period": period or f"{default_year}",
        "initial_balance": initial_balance,
        "final_balance": final_balance,
        "reported_daily_balances": {k: v for k, v in reported_daily.items()},
        "reported_final_balance": reported_final,
        "header_total_balance": header_total,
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

        hist_up = hist_str.upper().replace("Í", "I").replace("Ç", "C").replace("Ã", "A")
        if hist_up.startswith("SALDO"):
            # Totalizadores (SALDO ANTERIOR / SALDO TOTAL DISPONIVEL DIA / ...) não movimentam o saldo
            if "SALDO ANTERIOR" in hist_up or "SALDO INICIAL" in hist_up:
                if raw_bal is not None and pd.notna(raw_bal) and str(raw_bal).strip():
                    initial_bal = parse_bank_number(raw_bal)
                else:
                    initial_bal = val
                running_bal = initial_bal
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

        category = categorize_bank_transaction(hist_str, val)
        internal = category == "APLICACAO_AUTOMATICA_INTERNA"
        if internal:
            bal = running_bal  # movimento interno não altera o saldo total
        else:
            bal = running_bal + val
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
            "category": category,
            "internal": internal,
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

    fmt_money = 'R$ #,##0.00;[Red]R$ -#,##0.00'
    font_day = Font(name="Calibri", size=10, bold=True, color="1B365D")
    fill_day = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")
    font_int = Font(name="Calibri", size=10, italic=True, color="888888")

    def _date_key(t):
        return str(t.get("trans_date") or t.get("trans_date_br") or "")

    txs = parsed_statement.get("transactions", [])
    reported_daily = parsed_statement.get("reported_daily_balances") or {}
    initial_dec = Decimal(str(parsed_statement.get("initial_balance", 0) or 0))

    def _write_day_total(row, date_br, movement, end_bal):
        ws.cell(row=row, column=1, value=date_br)
        ws.cell(row=row, column=2, value="TOTAL DO DIA (movimentação líquida)")
        c5 = ws.cell(row=row, column=5, value=float(movement))
        c6 = ws.cell(row=row, column=6, value=float(end_bal))
        for col in range(1, 7):
            c = ws.cell(row=row, column=col)
            c.font = font_day
            c.fill = fill_day
            c.border = border_thin
        c5.number_format = fmt_money
        c6.number_format = fmt_money
        c5.alignment = Alignment(horizontal="right")
        c6.alignment = Alignment(horizontal="right")
        ws.cell(row=row, column=1).alignment = Alignment(horizontal="center")

    current_row = header_row + 1
    daily_rows = []  # (iso, date_br, movement, end_balance)
    day_move = Decimal("0.00")
    day_key = None
    day_br = ""
    last_bal = initial_dec

    for idx, t in enumerate(txs):
        k = _date_key(t)
        if day_key is not None and k != day_key:
            _write_day_total(current_row, day_br, day_move, last_bal)
            daily_rows.append((day_key, day_br, day_move, last_bal))
            current_row += 1
            day_move = Decimal("0.00")
        day_key = k
        day_br = t.get("trans_date_br") or t.get("trans_date")

        dt = day_br
        hist = t.get("history", "")
        cp = t.get("counterparty", "")
        tax = t.get("cnpj_cpf", "")
        amt = Decimal(str(t.get("amount", 0) or 0))
        internal = bool(t.get("internal"))
        bal_dec = Decimal(str(t.get("balance", 0) or 0))
        if not internal:
            day_move += amt
        last_bal = bal_dec

        c1 = ws.cell(row=current_row, column=1, value=dt)
        c2 = ws.cell(row=current_row, column=2, value=hist + (" (interno - não altera saldo)" if internal else ""))
        c3 = ws.cell(row=current_row, column=3, value=cp)
        c4 = ws.cell(row=current_row, column=4, value=tax)
        c5 = ws.cell(row=current_row, column=5, value=float(amt))
        c6 = ws.cell(row=current_row, column=6, value=float(bal_dec))

        c1.alignment = Alignment(horizontal="center", vertical="center")
        c2.alignment = Alignment(horizontal="left", vertical="center")
        c3.alignment = Alignment(horizontal="left", vertical="center")
        c4.alignment = Alignment(horizontal="center", vertical="center")
        c5.alignment = Alignment(horizontal="right", vertical="center")
        c6.alignment = Alignment(horizontal="right", vertical="center")

        for c in (c1, c2, c3, c4, c6):
            c.font = font_int if internal else font_data
        c5.font = font_int if internal else (font_pos if amt >= 0 else font_neg)

        c5.number_format = fmt_money
        c6.number_format = fmt_money

        for c in (c1, c2, c3, c4, c5, c6):
            c.border = border_thin
            if current_row % 2 == 0:
                c.fill = fill_zebra

        current_row += 1

    if day_key is not None:
        _write_day_total(current_row, day_br, day_move, last_bal)
        daily_rows.append((day_key, day_br, day_move, last_bal))
        current_row += 1

    # Auto-adjust column widths
    ws.column_dimensions["A"].width = 14
    ws.column_dimensions["B"].width = 45
    ws.column_dimensions["C"].width = 30
    ws.column_dimensions["D"].width = 22
    ws.column_dimensions["E"].width = 18
    ws.column_dimensions["F"].width = 18

    # Aba "Resumo Diário": movimentação líquida por dia + conferência com SALDO TOTAL DISPONÍVEL DIA do extrato
    ws2 = wb.create_sheet("Resumo Diário")
    hdrs = ["Data", "Saldo anterior", "Entradas", "Saídas", "Movimento líquido", "Saldo final (calculado)", "Saldo do extrato (dia)", "Diferença"]
    for ci, h in enumerate(hdrs, start=1):
        c = ws2.cell(row=1, column=ci, value=h)
        c.font = font_header
        c.fill = fill_header
        c.alignment = Alignment(horizontal="center")
    prev = initial_dec
    r2 = 2
    for iso, d_br, mv, endb in daily_rows:
        day_items = [x for x in txs if _date_key(x) == iso and not x.get("internal")]
        ins = sum((Decimal(str(x["amount"])) for x in day_items if Decimal(str(x["amount"])) > 0), Decimal("0.00"))
        outs = sum((Decimal(str(x["amount"])) for x in day_items if Decimal(str(x["amount"])) < 0), Decimal("0.00"))
        rep = reported_daily.get(iso)
        vals = [d_br, float(prev), float(ins), float(outs), float(mv), float(endb),
                float(rep) if rep is not None else None,
                float(Decimal(str(endb)) - Decimal(str(rep))) if rep is not None else None]
        for ci, v in enumerate(vals, start=1):
            c = ws2.cell(row=r2, column=ci, value=v)
            c.border = border_thin
            if ci > 1:
                c.number_format = fmt_money
                c.alignment = Alignment(horizontal="right")
            else:
                c.alignment = Alignment(horizontal="center")
        prev = endb
        r2 += 1
    for ci, w in enumerate([14, 18, 18, 18, 20, 24, 24, 16], start=1):
        ws2.column_dimensions[get_column_letter(ci)].width = w

    wb.save(output_path)
    return output_path


def convert_multiple_bank_statements_to_excel(
    parsed_items: List[Tuple[str, Dict[str, Any]]],
    output_path: str,
) -> str:
    """
    Converts multiple parsed bank statements [(original_filename, parsed_dict), ...]
    into a single Excel workbook with a 'Resumo' sheet + 1 structured sheet per file.
    """
    wb = openpyxl.Workbook()
    ws_sum = wb.active
    ws_sum.title = "Resumo"

    font_header = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    font_bold = Font(name="Calibri", size=10, bold=True, color="0F172A")
    font_reg = Font(name="Calibri", size=10, color="1E293B")
    font_pos = Font(name="Calibri", size=10, bold=True, color="166534")
    font_neg = Font(name="Calibri", size=10, bold=True, color="991B1B")
    fill_navy = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    fill_sub = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")
    thin = Side(style="thin", color="CBD5E1")
    border_thin = Border(left=thin, right=thin, top=thin, bottom=thin)
    fmt_money = 'R$ #,##0.00;[Red]R$ -#,##0.00'

    sum_headers = ["Arquivo", "Banco", "Período", "Lançamentos", "Entradas (R$)", "Saídas (R$)", "Líquido (R$)", "Saldo Final (R$)"]
    for ci, h in enumerate(sum_headers, start=1):
        c = ws_sum.cell(row=1, column=ci, value=h)
        c.font = font_header
        c.fill = fill_navy
        c.border = border_thin
        c.alignment = Alignment(horizontal="center" if ci in (3, 4) else ("right" if ci >= 5 else "left"))
    ws_sum.row_dimensions[1].height = 24

    used_titles = {"Resumo"}
    for file_idx, (orig_name, parsed) in enumerate(parsed_items, start=1):
        stem = re.sub(r'[\\/*?:\[\]]', "_", Path(orig_name).stem).strip() or f"Extrato_{file_idx}"
        title = stem[:31]
        suf = 2
        while title in used_titles:
            title = f"{stem[:27]}_{suf}"
            suf += 1
        used_titles.add(title)

        txs = parsed.get("transactions", [])
        real_txs = [t for t in txs if not t.get("internal")]
        ins = sum((Decimal(str(t["amount"])) for t in real_txs if Decimal(str(t["amount"])) > 0), Decimal("0.00"))
        outs = sum((Decimal(str(t["amount"])) for t in real_txs if Decimal(str(t["amount"])) < 0), Decimal("0.00"))
        net = ins + outs
        final_bal = Decimal(str(parsed.get("final_balance", 0)))

        r_sum = file_idx + 1
        row_vals = [orig_name, parsed.get("bank_name", ""), parsed.get("period", ""), len(real_txs), float(ins), float(outs), float(net), float(final_bal)]
        for ci, v in enumerate(row_vals, start=1):
            c = ws_sum.cell(row=r_sum, column=ci, value=v)
            c.font = font_reg
            c.border = border_thin
            if ci == 4:
                c.alignment = Alignment(horizontal="center")
            elif ci >= 5:
                c.number_format = fmt_money
                c.alignment = Alignment(horizontal="right")

        ws = wb.create_sheet(title=title)
        ws.cell(row=1, column=1, value=f"{parsed.get('bank_name', '')} — {parsed.get('company_name', orig_name)}").font = font_bold
        ws.cell(row=2, column=1, value=f"Arquivo: {orig_name} | Período: {parsed.get('period', '')}").font = font_reg
        col_headers = ["Data", "Lançamento", "Razão Social", "CNPJ/CPF", "Valor (R$)", "Saldo (R$)"]
        for ci, h in enumerate(col_headers, start=1):
            c = ws.cell(row=4, column=ci, value=h)
            c.font = font_header
            c.fill = fill_navy
            c.border = border_thin
            c.alignment = Alignment(horizontal="center" if ci in (1, 4) else ("right" if ci >= 5 else "left"))
        ws.row_dimensions[4].height = 22

        for t_idx, tx in enumerate(txs, start=5):
            amt = float(tx.get("amount", 0))
            bal = float(tx.get("balance", 0))
            vals = [
                tx.get("trans_date_br") or tx.get("trans_date", ""),
                tx.get("history", ""),
                tx.get("counterparty", ""),
                tx.get("cnpj_cpf", ""),
                amt,
                bal,
            ]
            for ci, v in enumerate(vals, start=1):
                c = ws.cell(row=t_idx, column=ci, value=v)
                c.border = border_thin
                c.font = font_reg
                if ci in (1, 4):
                    c.alignment = Alignment(horizontal="center")
                elif ci == 5:
                    c.number_format = fmt_money
                    c.alignment = Alignment(horizontal="right")
                    c.font = font_neg if amt < 0 else font_pos
                elif ci == 6:
                    c.number_format = fmt_money
                    c.alignment = Alignment(horizontal="right")
                    c.fill = fill_sub if tx.get("internal") else PatternFill(fill_type=None)

        ws.freeze_panes = "A5"
        for ci, w in enumerate([14, 48, 28, 20, 18, 18], start=1):
            ws.column_dimensions[get_column_letter(ci)].width = w

    ws_sum.freeze_panes = "A2"
    for ci, w in enumerate([34, 22, 24, 14, 18, 18, 18, 18], start=1):
        ws_sum.column_dimensions[get_column_letter(ci)].width = w

    wb.save(output_path)
    return output_path
