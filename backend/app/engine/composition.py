
from decimal import Decimal


def money(v):
    return Decimal(str(v or 0)).quantize(
        Decimal("0.01")
    )


def composition_sources(result, transactions, default_filename=None):
    visible_ids = {row["transaction_id"] for row in result["rows"] if row.get("transaction_id")}
    source_ids = visible_ids.copy()
    for detail in result["payment_details"]:
        invoice_id = detail["invoice_trans_id"]
        payment_id = detail["payment_trans_id"]
        if invoice_id in visible_ids or payment_id in visible_ids:
            source_ids.update((invoice_id, payment_id))

    sources = {}
    for row in transactions:
        if row["id"] not in source_ids:
            continue
        sources[row["id"]] = {
            "origin": "RAZAO",
            "filename": row.get("source_filename") or default_filename,
            "row_numbers": [row["source_row"]] if row.get("source_row") else [],
            "date": row["trans_date"],
            "history": row["history"],
            "nf": row.get("extracted_nf"),
            "supplier": row.get("extracted_supplier"),
            "direction": row["trans_type"],
            "amount": row["amount"],
            "reported_balance": row.get("reported_balance"),
        }
    for row in result["opening_rows"]:
        entry_id = f'OPENING:{row["opening_index"]}'
        if entry_id not in source_ids:
            continue
        source = row.get("opening_source") or {}
        sources[entry_id] = {
            "origin": "SALDO_ANTERIOR",
            "filename": source.get("filename"),
            "sheet": source.get("sheet"),
            "row_numbers": source.get("row_numbers", []),
            "date": row.get("trans_date"),
            "history": row.get("history"),
            "nf": row.get("extracted_nf"),
            "supplier": row.get("extracted_supplier"),
            "amount": row["original"],
        }
    return sources


def composition(job, transactions, opening=None, *, verified_no_movements=False):

    rows = []

    def add(kind, value, t, residual=None, matched=None):

        value = money(value)

        if value == 0:
            return

        original = money(
            t.get("amount", t.get("original", abs(value)))
        )

        matched = money(matched)

        if residual is None:
            residual = abs(value)

        residual = money(residual)

        row = {
            "kind": kind,
            "value": str(value),
            "date": t.get("trans_date", ""),
            "nf": t.get("extracted_nf", ""),
            "supplier": t.get("extracted_supplier", ""),
            "history": t.get("history", ""),
            "original": str(abs(original)),
            "matched_amount": str(matched),
            "remaining_amount": str(residual),
            "status": kind
        }

        if t.get("id"):
            row["transaction_id"] = t["id"]

        if kind in (
            "Nota em aberto",
            "Nota em aberto - Sem pagamento (Crédito)",
            "Faturamento em aberto - Sem recebimento (Débito)",
            "Débito residual",
            "Pagamento pendente - Sem provisão vinculada (Débito)",
            "Recebimento pendente",
            "Recebimento pendente - Sem NF vinculada (Crédito)",
            "Nota parcialmente baixada",
            "Nota parcialmente baixada (Crédito)",
            "Nota fiscal - Baixa parcial (Crédito)",
            "Nota parcialmente baixada (Débito)",
            "Faturamento - Baixa parcial (Débito)",
            "Pagamento parcialmente utilizado",
            "Pagamento parcialmente utilizado (Débito)",
            "Pagamento - Saldo não utilizado / Parcial (Débito)",
            "Recebimento parcialmente utilizado (Crédito)",
            "Recebimento - Saldo não utilizado / Parcial (Crédito)",
        ):
            row["status"] = (
                "PARCIALMENTE CONCILIADO"
                if matched > 0
                else "EM ABERTO"
            )
        elif kind == "Diverg\u00eancia de centavos":
            row["status"] = "DIVERGÊNCIA DE CENTAVOS"

        rows.append(row)

    initial = money(job["initial_balance"])

    if opening is None:

        add(
            "Saldo anterior",
            initial,
            {
                "history": "Saldo anterior sem detalhamento"
            }
        )

        opening_difference = Decimal("0.00")

    else:

        for item in opening:

            add(
                "Saldo anterior detalhado",
                money(item["value"]),
                item
            )

        opening_difference = initial - sum(
            (money(item["value"]) for item in opening),
            Decimal("0.00")
        )

        if opening_difference:

            add(
                "Saldo anterior nao detalhado",
                opening_difference,
                {
                    "history": (
                        "Diferenca entre saldo anterior do razao "
                        "e planilha complementar; "
                        "pendente de comprovacao"
                    )
                }
            )

    account_type = job.get("account_type", "PAYABLE")

    for t in transactions:

        if account_type == "RECEIVABLE":
            sign = 1 if t["trans_type"] == "DEBIT" else -1
            inv_type = "DEBIT"
        else:
            sign = -1 if t["trans_type"] == "CREDIT" else 1
            inv_type = "CREDIT"

        residual = money(t["remaining_amount"])
        matched = money(t["matched_amount"])

        if residual:

            if matched > 0:
                if account_type == "RECEIVABLE":
                    kind = (
                        "Faturamento - Baixa parcial (Débito)"
                        if t["trans_type"] == "DEBIT"
                        else "Recebimento - Saldo não utilizado / Parcial (Crédito)"
                    )
                else:
                    kind = (
                        "Nota fiscal - Baixa parcial (Crédito)"
                        if sign == -1
                        else "Pagamento - Saldo não utilizado / Parcial (Débito)"
                    )
                add(
                    kind,
                    sign * residual,
                    t,
                    residual=residual,
                    matched=matched
                )
            else:
                if account_type == "RECEIVABLE":
                    kind = (
                        "Faturamento em aberto - Sem recebimento (Débito)"
                        if t["trans_type"] == "DEBIT"
                        else "Recebimento pendente - Sem NF vinculada (Crédito)"
                    )
                else:
                    kind = (
                        "Pagamento pendente - Sem provisão vinculada (Débito)"
                        if sign == 1
                        else "Nota em aberto - Sem pagamento (Crédito)"
                    )
                add(
                    kind,
                    sign * residual,
                    t,
                    residual=residual,
                    matched=matched
                )

        if t["status"] == "DIVERGENCIA_CENTAVOS":

            difference = (
                money(t["amount"])
                - matched
                - residual
            )

            add(
                "Diverg\u00eancia de centavos",
                sign * difference,
                t,
                residual=abs(difference),
                matched=matched
            )

    total = sum(
        (money(r["value"]) for r in rows),
        Decimal("0.00")
    )

    reported = money(job["final_reported_balance"])

    return {
        "rows": rows,
        "total": str(total),
        "reported": str(reported),
        "difference": str(total - reported),
        "valid": total == reported and (bool(transactions) or verified_no_movements),
        "opening_attached": opening is not None,
        "opening_difference": str(opening_difference),
        "opening_complete": (
            opening is not None
            and opening_difference == 0
        )
    }
