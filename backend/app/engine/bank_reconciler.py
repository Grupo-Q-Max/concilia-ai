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
from collections import Counter, defaultdict
from decimal import Decimal
from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime

from app.engine.bank_matching import GROUP_WORK_BUDGET, best_exact_match, exact_index, unique_group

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


def _is_sweep(history: str) -> bool:
    text = history.upper()
    markers = ("RES/APL", "APLIC AUT", "RESG AUT", "APLICACAO AUTOMATICA", "RESGATE AUTOMATICO")
    return any(marker in text for marker in markers) and not any(marker in text for marker in ("REND", "JUROS"))


def run_bank_reconciliation(
    bank_statement: Dict[str, Any],
    ledger_transactions: List[Dict[str, Any]],
    ledger_initial_balance: Decimal,
    ledger_final_balance: Decimal,
    account_code: str = "1.1.1.02.000003",
    company_name: str = "VEGA INDL E MERCANTIL DE PRODUTOS ALIMENTÍCIOS LTDA.",
    group_ledger_entries: bool = True,
    ledger_has_declared_balances: bool = True,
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
    reported_final = bank_statement.get("reported_final_balance")
    bank_final = to_dec(reported_final if reported_final is not None else bank_statement.get("final_balance"))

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
            "internal": bool(t.get("internal")) or _is_sweep(t.get("history", "")),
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

    bank_index = exact_index(b_items)
    ledger_index = exact_index(l_items)
    for b in b_items:
        best, ambiguous = best_exact_match(b, ledger_index)
        if best:
            reverse, reverse_ambiguous = best_exact_match(best, bank_index)
            ambiguous = reverse_ambiguous or (reverse is not None and reverse is not b)
        if ambiguous:
            b["note"] = "Há mais de uma correspondência por data e valor. Confira a contraparte e o documento."
        elif not b["date_obj"]:
            b["note"] = "Data do extrato ausente ou inválida."
        elif best:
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

    if group_ledger_entries:
        by_month = defaultdict(list)
        repeated_bank = Counter((b["date_obj"], b["type"], b["abs_amount"]) for b in b_items if not b["matched"])
        budget = GROUP_WORK_BUDGET
        for entry in l_items:
            if entry["date_obj"] and not entry["matched"]:
                day = entry["date_obj"]
                by_month[entry["type"], day.year, day.month].append(entry)

        for b in sorted(b_items, key=lambda item: item["date_obj"] or datetime.max):
            day = b["date_obj"]
            if b["matched"] or b["note"] or not day or b["abs_amount"] <= 0:
                continue
            candidates = [
                entry for entry in by_month.get((b["type"], day.year, day.month), ())
                if not entry["matched"] and 0 < entry["abs_amount"] < b["abs_amount"]
            ]
            if len(candidates) < 2:
                continue
            if repeated_bank[(day, b["type"], b["abs_amount"])] > 1:
                b["note"] = "Há lançamentos bancários iguais no mesmo dia. Revise o agrupamento."
                continue
            selected, budget, reason = unique_group(
                int(b["abs_amount"] * 100),
                [int(entry["abs_amount"] * 100) for entry in candidates],
                budget,
            )
            if reason:
                b["note"] = f"Confira o agrupamento: {reason}."
            if not selected:
                continue

            group = [candidates[i] for i in selected]
            b["matched"] = True
            for entry in group:
                entry["matched"] = True
                b["matched_ledger_ids"].append(entry["id"])
            composition = " + ".join(
                f"{entry['date_obj']:%d/%m/%Y} · {entry['history']} (R$ {entry['abs_amount']:.2f})"
                if entry["date_obj"] else f"{entry['history']} (R$ {entry['abs_amount']:.2f})"
                for entry in group
            )
            note = f"Extrato de R$ {b['abs_amount']:.2f} = {len(group)} lançamentos no Razão: {composition}."
            movements_table.append({
                "date": b["date"], "movement": b["counterparty"] or b["history"][:45],
                "bank_history": b["history"],
                "ledger_history": " + ".join(entry["history"] for entry in group),
                "amount": str(b["abs_amount"]), "signed_amount": str(b["amount"]),
                "type": b["type"], "result": "OK*", "notes": note,
                "matched_type": "AGRUPADO_N_1",
            })
            attention_points.append(f"Em {b['date']}: {note}")

    # PASS 3: Internal Bank Sweeps (APLICACAO_AUTOMATICA_INTERNA)
    for b in b_items:
        if not b["matched"] and not b["note"]:
            if b["internal"]:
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

    pending_ledger = [entry for entry in l_items if not entry["matched"]]
    for entry in pending_ledger:
        note = "Data do Razão ausente ou inválida." if not entry["date_obj"] else "Lançamento do Razão sem correspondência no extrato."
        attention_points.append(f"{note} R$ {entry['abs_amount']} ({entry['history']}).")
        movements_table.append({
            "date": entry["date"], "movement": entry["history"], "bank_history": "",
            "ledger_history": entry["history"], "amount": str(entry["abs_amount"]),
            "signed_amount": str(entry["amount"]), "type": entry["type"], "result": "PENDENTE",
            "notes": note, "matched_type": "SOMENTE_RAZAO",
        })

    movements_table.sort(key=lambda item: parse_date(item["date"]) or datetime.max)

    daily_map = defaultdict(lambda: {"bank_mov": Decimal(0), "ledger_mov": Decimal(0)})
    for entry in l_items:
        if entry["date_obj"]:
            daily_map[entry["date_obj"]]["ledger_mov"] += entry["amount"]
    for b in b_items:
        if not b["date_obj"]:
            continue
        daily_values = daily_map[b["date_obj"]]
        if not b["internal"]:
            daily_values["bank_mov"] += b["amount"]
    sorted_dates = sorted(daily_map)

    daily_movements = []
    initial_dt_label = "Saldo anterior"
    if sorted_dates:
        initial_dt_label = f"Anterior ({sorted_dates[0]:%d/%m})"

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
            "date": dt.strftime("%d/%m/%Y"),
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

    diff_global = diff_final
    balance_check = bank_statement.get("balance_check") or bank_statement.get("scan_balance_check")
    extracted_difference = to_dec(balance_check.get("difference")) if balance_check else Decimal(0)
    incomplete_evidence = (
        bank_statement.get("has_reported_initial_balance") is False
        or bank_statement.get("has_reported_final_balance") is False
        or not ledger_has_declared_balances or not ledger_transactions or not bank_txs
    )
    if incomplete_evidence:
        attention_points.append("A conferência está incompleta. Confira os saldos declarados e os lançamentos das duas origens.")
    if extracted_difference:
        attention_points.append(
            f"O saldo calculado pelos lançamentos difere do saldo declarado no extrato em R$ {abs(extracted_difference):.2f}."
        )

    if not saldos_conciliados or extracted_difference:
        status_final = "DIVERGENTE"
        conclusion_text = (
            f"Diferença entre extrato e Razão na abertura de R$ {diff_initial:.2f} "
            f"e no fechamento de R$ {diff_final:.2f}."
        )
        if extracted_difference:
            conclusion_text = f"{conclusion_text} {attention_points[-1]}"
    elif pending_movements or incomplete_evidence:
        status_final = "CONCILIADO_COM_RESSALVAS"
        conclusion_text = f"Os saldos comparados coincidem. Revise {pending_movements} pendência(s) e os pontos de atenção."
    else:
        status_final = "CONCILIADO"
        conclusion_text = "Os saldos inicial e final conferem e os lançamentos foram conciliados."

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
            "pending_ledger_items": len(pending_ledger),
            "rate_pct": round((conciliated_movements / total_bank_movements * 100), 1) if total_bank_movements > 0 else 0.0
        },
        "daily_movements": daily_movements,
        "movements": movements_table,
        "attention_points": attention_points,
        "final_position": {
            "date": sorted_dates[-1].strftime("%d/%m/%Y") if sorted_dates else "Fechamento",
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
        (f"Saldo bancário conciliado em {fp.get('date', 'do período')}", float(fp.get("bank_final", 0))),
        ("Saldo do extrato", float(fp.get("bank_final", 0))),
        ("Saldo do razão", float(fp.get("ledger_final", 0))),
        ("Diferença", float(fp.get("difference", 0))),
        ("Status", fp.get("status", "PENDENTE"))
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

