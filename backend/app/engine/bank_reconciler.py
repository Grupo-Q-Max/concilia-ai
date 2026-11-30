"""
CONCILIA AI - Motor de Conciliação Bancária Automatizada & Auditoria
Cruza o Extrato Bancário (PDF/Excel) com o Razão Contábil da Conta Corrente Bancária (Ativo - 1.1.1.02...).
Executa:
1. Conferência de Saldos (Inicial, Final, Variação)
2. Conferência de Movimentações (1:1, N:1, 1:N com tolerância de data e valor)
3. Auditoria de Históricos e Pontos de Atenção Contábil
4. Posição Final e Laudo de Conciliação Bancária
"""

import uuid
from decimal import Decimal
from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime, timedelta

def to_dec(val: Any) -> Decimal:
    if val is None or val == "":
        return Decimal("0.00")
    if isinstance(val, Decimal):
        return val.quantize(Decimal("0.01"))
    try:
        clean = str(val).replace("R$", "").replace(" ", "").strip()
        if "," in clean and "." in clean:
            clean = clean.replace(".", "").replace(",", ".")
        elif "," in clean:
            clean = clean.replace(",", ".")
        return Decimal(clean).quantize(Decimal("0.01"))
    except Exception:
        return Decimal("0.00")


def parse_date(date_str: str) -> Optional[datetime]:
    if not date_str:
        return None
    s = str(date_str).strip()[:10]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    return None


def run_bank_reconciliation(
    bank_statement: Dict[str, Any],
    ledger_transactions: List[Dict[str, Any]],
    ledger_initial_balance: Decimal,
    ledger_final_balance: Decimal,
    account_code: str = "1.1.1.02.000003",
    company_name: str = "VEGA INDL E MERCANTIL DE PRODUTOS ALIMENTÍCIOS LTDA."
) -> Dict[str, Any]:
    """
    Performs full bank reconciliation between bank statement and ledger account.
    
    ACCOUNTING PRINCIPLE (Banco / Ativo Circulante):
    - No Extrato: 
        * Entrada / Recebimento = Positivo (+)
        * Saída / Pagamento = Negativo (-)
    - No Razão Contábil da Conta de Banco:
        * Débito = Entrada de recursos no Banco (+)
        * Crédito = Saída de recursos do Banco (-)
    """
    bank_txs = bank_statement.get("transactions", [])
    bank_initial = to_dec(bank_statement.get("initial_balance", "0.00"))
    bank_final = to_dec(bank_statement.get("final_balance", "0.00"))

    led_initial = to_dec(ledger_initial_balance)
    led_final = to_dec(ledger_final_balance)

    # 1. Conferência de Saldos
    diff_initial = abs(bank_initial - led_initial)
    diff_final = abs(bank_final - led_final)
    saldos_conciliados = (diff_initial == Decimal("0.00") and diff_final == Decimal("0.00"))

    # Prepare bank items
    b_items = []
    for i, t in enumerate(bank_txs):
        amt = to_dec(t.get("amount", "0.00"))
        b_items.append({
            "id": f"bank_{i}",
            "date": t.get("trans_date_br") or t.get("trans_date", ""),
            "date_obj": parse_date(t.get("trans_date", "")),
            "history": t.get("history", ""),
            "counterparty": t.get("counterparty", ""),
            "cnpj_cpf": t.get("cnpj_cpf", ""),
            "category": t.get("category", "OUTROS"),
            "amount": amt,
            "abs_amount": abs(amt),
            "type": "ENTRADA" if amt > 0 else "SAIDA",
            "matched": False,
            "matched_ledger_ids": [],
            "note": ""
        })

    # Prepare ledger items
    # In ledger for Bank: DEBIT = Inflow (Entrada), CREDIT = Outflow (Saída)
    l_items = []
    for i, t in enumerate(ledger_transactions):
        raw_amt = to_dec(t.get("amount", "0.00"))
        trans_type = str(t.get("trans_type", "DEBIT")).upper()
        is_inflow = (trans_type == "DEBIT")
        l_items.append({
            "id": str(t.get("id") or f"ledger_{i}"),
            "date": t.get("trans_date", ""),
            "date_obj": parse_date(t.get("trans_date", "")),
            "history": t.get("history", ""),
            "counterparty": t.get("extracted_supplier", ""),
            "nf": t.get("extracted_nf", ""),
            "amount": raw_amt if is_inflow else -raw_amt,
            "abs_amount": abs(raw_amt),
            "type": "ENTRADA" if is_inflow else "SAIDA",
            "matched": False,
            "matched_bank_id": None
        })

    movements_table: List[Dict[str, Any]] = []
    attention_points: List[str] = []

    # PASS 1: Exact 1 to 1 Match (Same Type, Same Amount, Close Date <= 4 days)
    for b in b_items:
        if b["matched"]:
            continue
        candidates = [
            l for l in l_items
            if not l["matched"]
            and l["type"] == b["type"]
            and l["abs_amount"] == b["abs_amount"]
        ]
        if not candidates:
            continue

        # Sort by closest date
        best = None
        min_days = 999
        for c in candidates:
            if b["date_obj"] and c["date_obj"]:
                days = abs((b["date_obj"] - c["date_obj"]).days)
            else:
                days = 0
            if days < min_days and days <= 5:
                min_days = days
                best = c

        if best:
            b["matched"] = True
            best["matched"] = True
            b["matched_ledger_ids"].append(best["id"])

            note = ""
            res = "OK"
            # Check for history divergence
            bh = b["history"].upper()
            lh = best["history"].upper()
            if any(k in bh for k in ["DARF", "GPS", "INSS", "CSRF", "TRIBUTO"]) and "TRANSF" in lh:
                note = f"Histórico no razão genérico ('{best['history'][:35]}'), enquanto extrato identifica '{b['history'][:35]}'."
                res = "OK*"
                attention_points.append(f"Em {b['date']}: {note}")

            movements_table.append({
                "date": b["date"],
                "movement": b["counterparty"] or b["history"][:45],
                "bank_history": b["history"],
                "ledger_history": best["history"],
                "amount": str(b["abs_amount"]),
                "signed_amount": str(b["amount"]),
                "type": b["type"],
                "result": res,
                "notes": note,
                "matched_type": "EXATO_1_1"
            })

    # PASS 2: N to 1 Grouped Match (e.g. 1 Bank Outflow of 1.842,23 = CSRF 106,21 + INSS 1.736,02 in Ledger)
    for b in b_items:
        if b["matched"]:
            continue
        # Search subset of ledger transactions of same type and similar date that sum to b["abs_amount"]
        candidates = [
            l for l in l_items
            if not l["matched"]
            and l["type"] == b["type"]
            and l["abs_amount"] < b["abs_amount"]
        ]
        if len(candidates) >= 2:
            # Check pairs
            found_pair = None
            for i in range(len(candidates)):
                for j in range(i + 1, len(candidates)):
                    c1 = candidates[i]
                    c2 = candidates[j]
                    if c1["abs_amount"] + c2["abs_amount"] == b["abs_amount"]:
                        # Check date proximity
                        d1 = abs((b["date_obj"] - c1["date_obj"]).days) if (b["date_obj"] and c1["date_obj"]) else 0
                        d2 = abs((b["date_obj"] - c2["date_obj"]).days) if (b["date_obj"] and c2["date_obj"]) else 0
                        if d1 <= 5 and d2 <= 5:
                            found_pair = [c1, c2]
                            break
                if found_pair:
                    break

            # Check trios if not found
            if not found_pair and len(candidates) <= 20:
                for i in range(len(candidates)):
                    for j in range(i + 1, len(candidates)):
                        for k in range(j + 1, len(candidates)):
                            c1, c2, c3 = candidates[i], candidates[j], candidates[k]
                            if c1["abs_amount"] + c2["abs_amount"] + c3["abs_amount"] == b["abs_amount"]:
                                found_pair = [c1, c2, c3]
                                break
                        if found_pair:
                            break
                    if found_pair:
                        break

            if found_pair:
                b["matched"] = True
                for c in found_pair:
                    c["matched"] = True
                    b["matched_ledger_ids"].append(c["id"])

                comp_str = " + ".join(f"{c['history'][:25]} (R$ {c['abs_amount']})" for c in found_pair)
                note = f"Extrato: {b['history']} de R$ {b['abs_amount']}. Razão composto por: {comp_str}. Total contabilizado: R$ {b['abs_amount']}."
                movements_table.append({
                    "date": b["date"],
                    "movement": b["counterparty"] or b["history"][:45],
                    "bank_history": b["history"],
                    "ledger_history": " + ".join(c["history"] for c in found_pair),
                    "amount": str(b["abs_amount"]),
                    "signed_amount": str(b["amount"]),
                    "type": b["type"],
                    "result": "OK*",
                    "notes": note,
                    "matched_type": "AGRUPADO_N_1"
                })
                attention_points.append(f"Em {b['date']}: {note}")

    # PASS 3: Internal Bank Sweeps (APLICACAO_AUTOMATICA_INTERNA)
    for b in b_items:
        if not b["matched"]:
            bh = b["history"].upper()
            if any(k in bh for k in ["RES/APL", "APLIC AUT MAIS", "RESG AUT", "APLICACAO AUTOMATICA", "RESGATE AUTOMATICO", "APLIC AUT"]) and not any(k in bh for k in ["REND", "JUROS"]):
                b["matched"] = True
                movements_table.append({
                    "date": b["date"],
                    "movement": b["history"],
                    "bank_history": b["history"],
                    "ledger_history": "APLICAÇÃO/RESGATE AUTOMÁTICO (INTERNO DO BANCO)",
                    "amount": str(b["abs_amount"]),
                    "signed_amount": str(b["amount"]),
                    "type": b["type"],
                    "result": "OK (Interno)",
                    "notes": "Movimentação interna entre conta corrente e aplicação automática com resgate automático.",
                    "matched_type": "APLICACAO_INTERNA"
                })

    # Check for general attention points
    for b in b_items:
        if not b["matched"]:
            note = f"Lançamento no extrato bancário pendente de conciliação no razão: R$ {b['abs_amount']} ({b['history']})."
            attention_points.append(note)
            movements_table.append({
                "date": b["date"],
                "movement": b["history"],
                "bank_history": b["history"],
                "ledger_history": "NÃO LOCALIZADO NO RAZÃO",
                "amount": str(b["abs_amount"]),
                "signed_amount": str(b["amount"]),
                "type": b["type"],
                "result": "PENDENTE",
                "notes": "Pendente de contabilização no Razão.",
                "matched_type": "NAO_CONCILIADO"
            })

    for l in l_items:
        if not l["matched"]:
            note = f"Lançamento no razão contábil sem correspondência no extrato bancário: R$ {l['abs_amount']} ({l['history']})."
            attention_points.append(note)

    # Sort movements by date
    movements_table.sort(key=lambda m: (m.get("date") or ""))

    # BUILD DAILY MOVEMENTS & BALANCE EVOLUTION
    daily_map: Dict[str, Dict[str, Decimal]] = {}
    for l in l_items:
        dt = l.get("date", "")
        if dt:
            d_clean = dt.split(" ")[0].strip()
            if "-" in d_clean and len(d_clean) == 10:
                parts = d_clean.split("-")
                d_clean = f"{parts[2]}/{parts[1]}/{parts[0]}"
            if d_clean not in daily_map:
                daily_map[d_clean] = {"bank_mov": Decimal("0.00"), "ledger_mov": Decimal("0.00")}
            daily_map[d_clean]["ledger_mov"] += l.get("amount", Decimal("0.00"))

    for b in b_items:
        bh = b["history"].upper()
        is_sweep = any(k in bh for k in ["RES/APL", "APLIC AUT MAIS", "RESG AUT", "APLICACAO AUTOMATICA", "RESGATE AUTOMATICO", "APLIC AUT"]) and not any(k in bh for k in ["REND", "JUROS"])
        dt = b.get("date", "")
        if dt:
            d_clean = dt.split(" ")[0].strip()
            if "-" in d_clean and len(d_clean) == 10:
                parts = d_clean.split("-")
                d_clean = f"{parts[2]}/{parts[1]}/{parts[0]}"
            if d_clean not in daily_map:
                daily_map[d_clean] = {"bank_mov": Decimal("0.00"), "ledger_mov": Decimal("0.00")}
            if not is_sweep:
                daily_map[d_clean]["bank_mov"] += b["amount"]

    def sort_key_date(d_str: str):
        parts = d_str.split("/")
        if len(parts) == 3:
            return (int(parts[2]), int(parts[1]), int(parts[0]))
        elif len(parts) == 2:
            return (2026, int(parts[1]), int(parts[0]))
        return (9999, 0, 0)

    sorted_dates = sorted(daily_map.keys(), key=sort_key_date)

    daily_movements = []
    initial_dt_label = "Saldo anterior"
    if sorted_dates:
        p_d = sorted_dates[0].split("/")
        if len(p_d) >= 2:
            initial_dt_label = f"Anterior ({p_d[0]}/{p_d[1]})"

    daily_movements.append({
        "date": initial_dt_label,
        "net_movement": "–",
        "bank_balance": str(bank_initial),
        "ledger_balance": str(led_initial),
        "difference": str(abs(bank_initial - led_initial)),
        "status": "OK" if bank_initial == led_initial else "DIVERGENTE"
    })

    curr_bank_bal = bank_initial
    curr_led_bal = led_initial

    for dt in sorted_dates:
        b_mov = daily_map[dt]["bank_mov"]
        l_mov = daily_map[dt]["ledger_mov"]
        curr_bank_bal += b_mov
        curr_led_bal += l_mov
        diff = abs(curr_bank_bal - curr_led_bal)

        net_val = b_mov if b_mov != Decimal("0.00") else l_mov
        net_str = f"{net_val:+,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") if net_val != Decimal("0.00") else "0,00"

        daily_movements.append({
            "date": dt,
            "net_movement": net_str,
            "bank_balance": str(curr_bank_bal),
            "ledger_balance": str(curr_led_bal),
            "difference": str(diff),
            "status": "OK" if diff == Decimal("0.00") else "DIVERGENTE"
        })

    # Summary Position
    total_bank_movements = len(b_items)
    conciliated_movements = len([m for m in movements_table if m["result"] in ("OK", "OK*", "OK (Interno)")])
    pending_movements = len([m for m in movements_table if m["result"] == "PENDENTE"])

    diff_global = abs(bank_final - led_final)
    status_final = "CONCILIADO" if (diff_global == Decimal("0.00") and pending_movements == 0) else ("CONCILIADO_COM_RESSALVAS" if diff_global == Decimal("0.00") else "DIVERGENTE")

    conclusion_text = (
        "Não identifiquei divergência financeira entre o extrato bancário e o razão contábil. "
        "Os saldos inicial e final conferem e as movimentações analisadas encontram correspondência em valores."
        if status_final in ("CONCILIADO", "CONCILIADO_COM_RESSALVAS") else
        f"Identificada divergência entre o extrato bancário e o razão contábil de R$ {diff_global:,.2f}."
    )

    if attention_points:
        conclusion_text += " A ressalva é quanto à classificação e aos históricos contábeis, que merecem validação antes do fechamento definitivo."

    return {
        "id": str(uuid.uuid4()),
        "company_name": company_name,
        "account_code": account_code,
        "period": bank_statement.get("period", ""),
        "bank_name": bank_statement.get("bank_name", "Banco Itaú Unibanco"),
        "saldos": {
            "initial": {
                "bank": str(bank_initial),
                "ledger": str(led_initial),
                "difference": str(diff_initial),
                "status": "OK" if diff_initial == Decimal("0.00") else "DIVERGENTE"
            },
            "final": {
                "bank": str(bank_final),
                "ledger": str(led_final),
                "difference": str(diff_final),
                "status": "OK" if diff_final == Decimal("0.00") else "DIVERGENTE"
            },
            "difference_total": str(diff_final),
            "status": "OK" if saldos_conciliados else "DIVERGENTE"
        },
        "movements_summary": {
            "total_items": total_bank_movements,
            "conciliated_items": conciliated_movements,
            "pending_items": pending_movements,
            "rate_pct": round((conciliated_movements / total_bank_movements * 100), 1) if total_bank_movements > 0 else 100.0
        },
        "daily_movements": daily_movements,
        "movements": movements_table,
        "attention_points": attention_points,
        "final_position": {
            "date": bank_statement.get("transactions", [{}])[-1].get("trans_date_br", "31/07/2026") if bank_statement.get("transactions") else "Fechamento",
            "bank_final": str(bank_final),
            "ledger_final": str(led_final),
            "difference": str(diff_final),
            "status": status_final,
            "conclusion": conclusion_text
        }
    }


def export_bank_reconciliation_to_excel(
    reconciliation_data: Dict[str, Any],
    output_path: str
) -> str:
    """
    Generates a professional 3-sheet Excel workbook with the bank reconciliation report:
    1. Conferência de Saldos & Posição Final
    2. Conferência de Movimentações
    3. Pontos de Atenção Contábil & Laudo
    """
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

    wb = openpyxl.Workbook()
    
    # Styles
    navy = "1B365D"
    font_title = Font(name="Calibri", size=14, bold=True, color="1B365D")
    font_subtitle = Font(name="Calibri", size=10, italic=True, color="555555")
    font_sec = Font(name="Calibri", size=11, bold=True, color="1B365D")
    font_hdr = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    fill_hdr = PatternFill(start_color=navy, end_color=navy, fill_type="solid")
    font_cell = Font(name="Calibri", size=10)
    font_bold = Font(name="Calibri", size=10, bold=True)
    font_ok = Font(name="Calibri", size=10, bold=True, color="1B7A43")
    font_warn = Font(name="Calibri", size=10, bold=True, color="B45309")
    font_err = Font(name="Calibri", size=10, bold=True, color="B3261E")
    fill_zebra = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
    border_thin = Border(
        left=Side(style="thin", color="E0E0E0"),
        right=Side(style="thin", color="E0E0E0"),
        top=Side(style="thin", color="E0E0E0"),
        bottom=Side(style="thin", color="E0E0E0")
    )

    # Sheet 1: Conferência de Saldos
    ws1 = wb.active
    ws1.title = "1. Conferência de Saldos"

    ws1.cell(row=1, column=1, value="CONCILIAÇÃO BANCÁRIA — RELATÓRIO OFICIAL").font = font_title
    ws1.cell(row=2, column=1, value=f"Empresa: {reconciliation_data.get('company_name', '-')} | Conta: {reconciliation_data.get('account_code', '-')}").font = font_subtitle
    ws1.cell(row=3, column=1, value=f"Banco: {reconciliation_data.get('bank_name', '-')} | Período: {reconciliation_data.get('period', '-')}").font = font_subtitle

    ws1.cell(row=5, column=1, value="1. CONFERÊNCIA DOS SALDOS").font = font_sec

    s_headers = ["Descrição", "Extrato bancário", "Razão contábil", "Diferença", "Resultado"]
    for c_i, h in enumerate(s_headers, start=1):
        c = ws1.cell(row=6, column=c_i, value=h)
        c.font = font_hdr
        c.fill = fill_hdr
        c.alignment = Alignment(horizontal="center" if c_i > 1 else "left", vertical="center")

    saldos = reconciliation_data.get("saldos", {})
    init_b = float(saldos.get("initial", {}).get("bank", 0))
    init_l = float(saldos.get("initial", {}).get("ledger", 0))
    init_d = float(saldos.get("initial", {}).get("difference", 0))

    fin_b = float(saldos.get("final", {}).get("bank", 0))
    fin_l = float(saldos.get("final", {}).get("ledger", 0))
    fin_d = float(saldos.get("final", {}).get("difference", 0))

    rows_s = [
        ("Saldo inicial", init_b, init_l, init_d, "OK" if init_d == 0 else "DIVERGENTE"),
        ("Saldo final", fin_b, fin_l, fin_d, "OK" if fin_d == 0 else "DIVERGENTE"),
        ("Diferença", init_d, fin_d, fin_d, "R$ 0,00" if fin_d == 0 else f"R$ {fin_d:,.2f}")
    ]

    for r_idx, (desc, vb, vl, vd, res) in enumerate(rows_s, start=7):
        c1 = ws1.cell(row=r_idx, column=1, value=desc)
        c2 = ws1.cell(row=r_idx, column=2, value=vb)
        c3 = ws1.cell(row=r_idx, column=3, value=vl)
        c4 = ws1.cell(row=r_idx, column=4, value=vd)
        c5 = ws1.cell(row=r_idx, column=5, value=res)

        for c in (c1, c2, c3, c4, c5):
            c.border = border_thin
            c.font = font_cell
        c1.font = font_bold
        c5.font = font_ok if "OK" in res or res == "R$ 0,00" else font_err
        c2.number_format = 'R$ #,##0.00;[Red]R$ -#,##0.00'
        c3.number_format = 'R$ #,##0.00;[Red]R$ -#,##0.00'
        c4.number_format = 'R$ #,##0.00;[Red]R$ -#,##0.00'

    # Posição Final Block
    fp = reconciliation_data.get("final_position", {})
    ws1.cell(row=12, column=1, value="4. POSIÇÃO FINAL").font = font_sec
    fp_rows = [
        (f"Saldo bancário conciliado em {fp.get('date', '31/07/2026')}", float(fp.get("bank_final", 0))),
        ("Saldo do extrato", float(fp.get("bank_final", 0))),
        ("Saldo do razão", float(fp.get("ledger_final", 0))),
        ("Diferença", float(fp.get("difference", 0))),
        ("Status", fp.get("status", "CONCILIADO"))
    ]
    for r_idx, (k, v) in enumerate(fp_rows, start=13):
        c1 = ws1.cell(row=r_idx, column=1, value=k)
        c2 = ws1.cell(row=r_idx, column=2, value=v)
        c1.border = border_thin
        c2.border = border_thin
        c1.font = font_bold
        c2.font = font_ok if k == "Status" else font_cell
        if isinstance(v, float):
            c2.number_format = 'R$ #,##0.00;[Red]R$ -#,##0.00'

    ws1.cell(row=19, column=1, value="Conclusão:").font = font_bold
    ws1.cell(row=20, column=1, value=fp.get("conclusion", "")).font = font_cell

    ws1.column_dimensions["A"].width = 42
    ws1.column_dimensions["B"].width = 24
    ws1.column_dimensions["C"].width = 24
    ws1.column_dimensions["D"].width = 18
    ws1.column_dimensions["E"].width = 18

    # Sheet 2: Movimentação por Dia & Saldos
    ws_daily = wb.create_sheet(title="2. Movimentação por Dia")
    ws_daily.cell(row=1, column=1, value="2. CONFERÊNCIA DIÁRIA & EVOLUÇÃO DE SALDOS").font = font_sec
    ws_daily.cell(row=2, column=1, value="Totais de movimentação por dia e conferência do saldo acumulado (Extrato x Razão):").font = font_subtitle

    d_hdrs = ["Dia", "Movimento Líquido", "Saldo (Extrato)", "Saldo (Razão)", "Diferença", "Resultado"]
    for c_i, h in enumerate(d_hdrs, start=1):
        c = ws_daily.cell(row=4, column=c_i, value=h)
        c.font = font_hdr
        c.fill = fill_hdr
        c.alignment = Alignment(horizontal="center" if c_i in (1, 6) else ("right" if c_i in (2, 3, 4, 5) else "left"), vertical="center")

    curr_d_r = 5
    for row_d in reconciliation_data.get("daily_movements", []):
        dt = row_d.get("date", "")
        net_mov = row_d.get("net_movement", "0,00")
        b_bal = float(row_d.get("bank_balance", 0))
        l_bal = float(row_d.get("ledger_balance", 0))
        diff_val = float(row_d.get("difference", 0))
        st = row_d.get("status", "OK")

        c1 = ws_daily.cell(row=curr_d_r, column=1, value=dt)
        c2 = ws_daily.cell(row=curr_d_r, column=2, value=net_mov)
        c3 = ws_daily.cell(row=curr_d_r, column=3, value=b_bal)
        c4 = ws_daily.cell(row=curr_d_r, column=4, value=l_bal)
        c5 = ws_daily.cell(row=curr_d_r, column=5, value=diff_val)
        c6 = ws_daily.cell(row=curr_d_r, column=6, value=st)

        c1.alignment = Alignment(horizontal="center")
        c2.alignment = Alignment(horizontal="right")
        c3.alignment = Alignment(horizontal="right")
        c4.alignment = Alignment(horizontal="right")
        c5.alignment = Alignment(horizontal="right")
        c6.alignment = Alignment(horizontal="center")

        c3.number_format = 'R$ #,##0.00;[Red]R$ -#,##0.00'
        c4.number_format = 'R$ #,##0.00;[Red]R$ -#,##0.00'
        c5.number_format = 'R$ #,##0.00;[Red]R$ -#,##0.00'

        for c in (c1, c2, c3, c4, c5, c6):
            c.border = border_thin
            c.font = font_cell
            if curr_d_r % 2 == 0:
                c.fill = fill_zebra

        c1.font = font_bold
        c6.font = font_ok if st == "OK" else font_err

        curr_d_r += 1

    ws_daily.column_dimensions["A"].width = 22
    ws_daily.column_dimensions["B"].width = 24
    ws_daily.column_dimensions["C"].width = 24
    ws_daily.column_dimensions["D"].width = 24
    ws_daily.column_dimensions["E"].width = 20
    ws_daily.column_dimensions["F"].width = 16

    # Sheet 3: Movimentações
    ws2 = wb.create_sheet(title="3. Lançamentos Detalhados")
    ws2.cell(row=1, column=1, value="3. CONFERÊNCIA DAS MOVIMENTAÇÕES BANCÁRIAS").font = font_sec

    m_hdrs = ["Data", "Movimentação", "Extrato Bancário", "Razão Contábil", "Valor (R$)", "Resultado", "Notas / Auditoria"]
    for c_i, h in enumerate(m_hdrs, start=1):
        c = ws2.cell(row=3, column=c_i, value=h)
        c.font = font_hdr
        c.fill = fill_hdr
        c.alignment = Alignment(horizontal="center" if c_i in (1, 6) else ("right" if c_i == 5 else "left"), vertical="center")

    curr_r = 4
    for m in reconciliation_data.get("movements", []):
        dt = m.get("date", "")
        mov = m.get("movement", "")
        bh = m.get("bank_history", "")
        lh = m.get("ledger_history", "")
        amt = float(m.get("amount", 0))
        res = m.get("result", "OK")
        nt = m.get("notes", "")

        c1 = ws2.cell(row=curr_r, column=1, value=dt)
        c2 = ws2.cell(row=curr_r, column=2, value=mov)
        c3 = ws2.cell(row=curr_r, column=3, value=bh)
        c4 = ws2.cell(row=curr_r, column=4, value=lh)
        c5 = ws2.cell(row=curr_r, column=5, value=amt)
        c6 = ws2.cell(row=curr_r, column=6, value=res)
        c7 = ws2.cell(row=curr_r, column=7, value=nt)

        c1.alignment = Alignment(horizontal="center")
        c5.alignment = Alignment(horizontal="right")
        c6.alignment = Alignment(horizontal="center")
        c5.number_format = 'R$ #,##0.00'

        for c in (c1, c2, c3, c4, c5, c6, c7):
            c.border = border_thin
            c.font = font_cell
            if curr_r % 2 == 0:
                c.fill = fill_zebra

        if res == "OK":
            c6.font = font_ok
        elif res == "OK*":
            c6.font = font_warn
        else:
            c6.font = font_err

        curr_r += 1

    ws2.column_dimensions["A"].width = 14
    ws2.column_dimensions["B"].width = 30
    ws2.column_dimensions["C"].width = 35
    ws2.column_dimensions["D"].width = 35
    ws2.column_dimensions["E"].width = 18
    ws2.column_dimensions["F"].width = 14
    ws2.column_dimensions["G"].width = 45

    # Sheet 3: Pontos de Atenção Contábil
    ws3 = wb.create_sheet(title="3. Pontos de Atenção")
    ws3.cell(row=1, column=1, value="3. PONTOS DE ATENÇÃO CONTÁBIL E RECOMENDAÇÕES").font = font_sec
    ws3.cell(row=2, column=1, value="Apontamentos automáticos identificados na conciliação:").font = font_subtitle

    pts = reconciliation_data.get("attention_points", [])
    if not pts:
        ws3.cell(row=4, column=1, value="Nenhum ponto de divergência identificado. Todos os lançamentos foram conciliados com sucesso.").font = font_ok
    else:
        for idx, pt in enumerate(pts, start=4):
            ws3.cell(row=idx, column=1, value=f"• {pt}").font = font_cell

    ws3.column_dimensions["A"].width = 100

    wb.save(output_path)
    return output_path

