"""
CONCILIA AI - Accounting Context Detector
Detects whether an accounting ledger is:
- RECEIVABLE (Ativo / Contas a Receber / Clientes)
- PAYABLE (Passivo / Contas a Pagar / Fornecedores)

Based on Brazilian accounting principles:
1. Priority Rule: Accounting nature (debit = asset / receivable; credit = liability / payable)
   has the highest weight.
2. Keyword Confirmation: Transaction histories confirm or signal conflicts.
   - RECEIVABLE (ATIVO): Debits = "SERVICOS PRESTADOS", "FATURAMENTO", "EMISSAO", "VENDA".
                         Credits = "RECEBIMENTO", "BAIXA RECEBIMENTO", "TED RECEBIDA", "PIX RECEBIDO".
                         Counterparty = CLIENTE. Open balances = DEVEDOR (Debit > 0).
   - PAYABLE (PASSIVO):  Credits = "COMPRA", "AQUISICAO", "ENTRADA", "PROVISAO", "VALOR A SER RECOLHIDO".
                         Debits = "PAGAMENTO", "PAGTO", "PGTO", "PAGO", "TED", "PIX".
                         Counterparty = FORNECEDOR. Open balances = CREDOR (Credit < 0).
3. If nature and history strongly contradict, signal conflict.
"""
import re
from typing import Dict, Any, List, Optional
from decimal import Decimal

# Keywords for detection
RECEIVABLE_DEBIT_KW = [
    r"\bSERVICOS?\s+PRESTADOS?\b",
    r"\bPRESTACAO\s+DE\s+SERVICOS?\b",
    r"\bFATURAMENTO\b",
    r"\bEMISSAO\b",
    r"\bVENDA\b",
    r"\bDUPLICATA\s+A\s+RECEBER\b",
]

RECEIVABLE_CREDIT_KW = [
    r"\bRECEBIMENTO\b",
    r"\bRECEBTO\b",
    r"\bREC\.\b",
    r"\bBAIXA\s+RECEBIMENTO\b",
    r"\bCREDITO\s+EM\s+CONTA\b",
    r"\bTED\s+RECEBIDA\b",
    r"\bPIX\s+RECEBIDO\b",
]

PAYABLE_CREDIT_KW = [
    r"\bCOMPRA\b",
    r"\bAQUISICAO\b",
    r"\bENTRADA\s+CONFORME\b",
    r"\bPROVISAO\b",
    r"\bVALOR\s+A\s+SER\s+RECOLHIDO\b",
    r"\bFORNECEDOR\b",
]

PAYABLE_DEBIT_KW = [
    r"\bPAGAMENTO\b",
    r"\bPAGTO\b",
    r"\bPGTO\b",
    r"\bPAGO\b",
    r"\bDEBITO\s+EM\s+CONTA\b",
    r"\bTED\s+PAG\b",
    r"\bPIX\s+PAG\b",
]

CLIENT_TERMS = [
    r"\bCLIENTES?\b",
    r"\bA\s+RECEBER\b",
    r"\bDUPLICATAS\s+A\s+RECEBER\b",
    r"\bRECEBIVEIS\b",
    r"\bASSINANTES?\b",
    r"\bMENSALIDADES?\b",
]

SUPPLIER_TERMS = [
    r"\bFORNECEDORES?\b",
    r"\bA\s+PAGAR\b",
    r"\bCONTAS\s+A\s+PAGAR\b",
    r"\bOBRIGACOES?\b",
    r"\bA\s+RECOLHER\b",
]


def detect_accounting_context(
    metadata: Dict[str, Any],
    transactions: List[Dict[str, Any]],
    raw_header_text: str = ""
) -> Dict[str, Any]:
    """
    Detects account context: RECEIVABLE vs PAYABLE.
    Returns:
    {
        "account_type": "RECEIVABLE" | "PAYABLE",
        "account_nature": "DEVEDORA" | "CREDORA",
        "counterparty_label": "Cliente" | "Fornecedor",
        "counterparty_plural": "Clientes" | "Fornecedores",
        "invoice_label": "Faturamento / Notas a Receber" | "Notas Fiscais em Aberto",
        "payment_label": "Recebimentos Pendentes" | "Pagamentos Pendentes",
        "confidence": float (0.0 to 1.0),
        "conflict_detected": bool,
        "conflict_notes": Optional[str],
        "detection_reasons": List[str]
    }
    """
    nature_score = 0  # > 0 => RECEIVABLE, < 0 => PAYABLE
    keyword_score = 0
    reasons: List[str] = []
    
    account_code = str(metadata.get("account_code") or "").strip()
    full_text = f"{account_code} {raw_header_text} {metadata.get('company_name', '')}".upper()

    # 1. PRIORITY RULE: Accounting code inspection (weight = 10)
    # Brazilian standard chart of accounts:
    # 1.x.x -> Ativo Circulante (Clientes / Direitos)
    # 2.x.x -> Passivo Circulante (Fornecedores / Obrigações)
    code_match = re.search(r"\b([12])(?:\.\d+)+", account_code)
    if code_match:
        digit = code_match.group(1)
        if digit == "1":
            nature_score += 10
            reasons.append(f"Código contábil ({code_match.group(0)}) pertence ao Grupo 1 (Ativo / Contas a Receber).")
        elif digit == "2":
            nature_score -= 10
            reasons.append(f"Código contábil ({code_match.group(0)}) pertence ao Grupo 2 (Passivo / Contas a Pagar).")

    # 2. Account name / header keyword inspection (weight = 8)
    for term in CLIENT_TERMS:
        if re.search(term, full_text, re.I):
            nature_score += 8
            reasons.append(f"Termo de Clientes/Receber identificado no cabeçalho contábil ('{term}').")
            break

    for term in SUPPLIER_TERMS:
        if re.search(term, full_text, re.I):
            nature_score -= 8
            reasons.append(f"Termo de Fornecedores/Pagar identificado no cabeçalho contábil ('{term}').")
            break

    # 3. Initial / Reported balance indicator (D vs C) (weight = 5)
    raw_bal_str = str(metadata.get("raw_initial_balance") or "").upper()
    if " D" in raw_bal_str or raw_bal_str.endswith("D"):
        nature_score += 5
        reasons.append("Saldo anterior possui natureza Devedora (D), característica de Ativo.")
    elif " C" in raw_bal_str or raw_bal_str.endswith("C"):
        nature_score -= 5
        reasons.append("Saldo anterior possui natureza Credora (C), característica de Passivo.")

    # 4. Transaction history keywords (weight = 2 each match)
    rec_debit_count = 0
    rec_credit_count = 0
    pay_credit_count = 0
    pay_debit_count = 0

    for t in transactions:
        h = str(t.get("history") or "").upper()
        tt = t.get("trans_type")

        if tt == "DEBIT":
            if any(re.search(pat, h) for pat in RECEIVABLE_DEBIT_KW):
                rec_debit_count += 1
            if any(re.search(pat, h) for pat in PAYABLE_DEBIT_KW):
                pay_debit_count += 1
        elif tt == "CREDIT":
            if any(re.search(pat, h) for pat in RECEIVABLE_CREDIT_KW):
                rec_credit_count += 1
            if any(re.search(pat, h) for pat in PAYABLE_CREDIT_KW):
                pay_credit_count += 1

    total_receivable_kw = rec_debit_count + rec_credit_count
    total_payable_kw = pay_credit_count + pay_debit_count

    if total_receivable_kw > 0 or total_payable_kw > 0:
        if total_receivable_kw > total_payable_kw:
            keyword_score += min(15, total_receivable_kw * 2)
            reasons.append(
                f"Históricos confirmam Contas a Receber ({rec_debit_count} serviços prestados/faturamentos a débito e {rec_credit_count} recebimentos a crédito)."
            )
        elif total_payable_kw > total_receivable_kw:
            keyword_score -= min(15, total_payable_kw * 2)
            reasons.append(
                f"Históricos confirmam Contas a Pagar ({pay_credit_count} provisões/compras a crédito e {pay_debit_count} pagamentos a débito)."
            )

    # 5. Evaluate combined score and check for conflict
    total_score = nature_score + keyword_score
    conflict_detected = False
    conflict_notes = None

    # Priority Rule: If nature says one thing strongly but keywords say the exact opposite
    if nature_score >= 8 and keyword_score <= -8:
        conflict_detected = True
        conflict_notes = (
            "Aviso de conflito: O código/cabeçalho da conta indica Contas a Receber (Ativo), "
            "mas os históricos das transações contêm termos típicos de Contas a Pagar."
        )
    elif nature_score <= -8 and keyword_score >= 8:
        conflict_detected = True
        conflict_notes = (
            "Aviso de conflito: O código/cabeçalho da conta indica Contas a Pagar (Passivo), "
            "mas os históricos das transações contêm termos típicos de Contas a Receber (ex: Serviços Prestados / Recebimentos)."
        )

    # Determine final account_type
    # If nature_score is non-zero, it has higher priority
    if nature_score > 0:
        is_receivable = True
    elif nature_score < 0:
        is_receivable = False
    else:
        # Fallback to keyword score
        is_receivable = keyword_score > 0

    # Overwrite if keywords are overwhelmingly receivable (e.g. user imported a Clientes account where code wasn't standard)
    if not is_receivable and total_receivable_kw >= 5 and total_payable_kw == 0:
        is_receivable = True
        reasons.append("Preponderância absoluta de lançamentos de Clientes/Serviços Prestados/Recebimento.")

    if is_receivable:
        account_type = "RECEIVABLE"
        account_nature = "DEVEDORA"
        counterparty_label = "Cliente"
        counterparty_plural = "Clientes"
        invoice_label = "Faturamento / Notas a Receber"
        payment_label = "Recebimentos Pendentes"
    else:
        account_type = "PAYABLE"
        account_nature = "CREDORA"
        counterparty_label = "Fornecedor"
        counterparty_plural = "Fornecedores"
        invoice_label = "Notas Fiscais em Aberto"
        payment_label = "Pagamentos Pendentes"

    confidence = min(1.0, max(0.5, abs(total_score) / 20.0))

    return {
        "account_type": account_type,
        "account_nature": account_nature,
        "counterparty_label": counterparty_label,
        "counterparty_plural": counterparty_plural,
        "invoice_label": invoice_label,
        "payment_label": payment_label,
        "confidence": confidence,
        "conflict_detected": conflict_detected,
        "conflict_notes": conflict_notes,
        "detection_reasons": reasons,
    }
