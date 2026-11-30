import unittest
import sys
from pathlib import Path
from decimal import Decimal

backend_dir = Path(__file__).resolve().parent.parent
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from app.engine.bank_extractor import (
    parse_bank_number,
    clean_counterparty_name,
    categorize_bank_transaction,
    convert_bank_statement_to_excel
)
from app.engine.bank_reconciler import run_bank_reconciliation

class TestBankReconciliation(unittest.TestCase):

    def test_bank_number_and_cleaning(self):
        self.assertEqual(parse_bank_number("1.842,23-"), Decimal("-1842.23"))
        self.assertEqual(parse_bank_number("R$ 24.860,40"), Decimal("24860.40"))
        self.assertEqual(parse_bank_number("106,21 D"), Decimal("-106.21"))

        name = clean_counterparty_name("RECEBIMENTO PIX CASTAN APOIO EIRELI 02/07")
        self.assertIn("CASTAN APOIO", name)

        cat_tarifa = categorize_bank_transaction("TARIFA BANCARIA CESTA", Decimal("-5.19"))
        self.assertEqual(cat_tarifa, "TARIFA_BANCARIA")

        cat_darf = categorize_bank_transaction("PAGAMENTO DARF CODIGO 5952", Decimal("-1842.23"))
        self.assertEqual(cat_darf, "TRIBUTO")

    def test_bank_reconciliation_vega_scenario(self):
        # Exact scenario from user prompt: VEGA INDL E MERCANTIL
        bank_statement = {
            "bank_name": "Banco Itaú Unibanco",
            "company_name": "VEGA INDL E MERCANTIL DE PRODUTOS ALIMENTÍCIOS LTDA.",
            "period": "01/07/2026 a 31/07/2026",
            "initial_balance": Decimal("60616.17"),
            "final_balance": Decimal("49667.69"),
            "transactions": [
                {"trans_date": "2026-07-01", "trans_date_br": "01/07/2026", "history": "Tarifa bancária", "amount": Decimal("-5.19"), "balance": Decimal("60610.98")},
                {"trans_date": "2026-07-02", "trans_date_br": "02/07/2026", "history": "Recebimento Castan Apoio", "amount": Decimal("24860.40"), "balance": Decimal("85471.38")},
                {"trans_date": "2026-07-06", "trans_date_br": "06/07/2026", "history": "Pagamentos fornecedores", "amount": Decimal("-14045.99"), "balance": Decimal("71425.39")},
                {"trans_date": "2026-07-10", "trans_date_br": "10/07/2026", "history": "Tributos e fornecedores", "amount": Decimal("-61420.83"), "balance": Decimal("10004.56")},
                {"trans_date": "2026-07-15", "trans_date_br": "15/07/2026", "history": "SANEP", "amount": Decimal("-254.83"), "balance": Decimal("9749.73")},
                {"trans_date": "2026-07-16", "trans_date_br": "16/07/2026", "history": "Recebimento Castan Apoio", "amount": Decimal("24089.23"), "balance": Decimal("33838.96")},
                {"trans_date": "2026-07-17", "trans_date_br": "17/07/2026", "history": "Tributos Indaiatuba", "amount": Decimal("-8662.55"), "balance": Decimal("25176.41")},
                # Em 20/07: DARF no extrato de 1.842,23 + outros fornecedores 24.527,82 = 26.370,05
                {"trans_date": "2026-07-20", "trans_date_br": "20/07/2026", "history": "DARF TRIBUTOS FEDERAIS", "amount": Decimal("-1842.23"), "balance": Decimal("23334.18")},
                {"trans_date": "2026-07-20", "trans_date_br": "20/07/2026", "history": "Pagamentos fornecedores", "amount": Decimal("-24527.82"), "balance": Decimal("-1193.64")},
                {"trans_date": "2026-07-24", "trans_date_br": "24/07/2026", "history": "DARF", "amount": Decimal("-6820.10"), "balance": Decimal("-8013.74")},
                {"trans_date": "2026-07-27", "trans_date_br": "27/07/2026", "history": "Recebimento e pagamento", "amount": Decimal("-6744.61"), "balance": Decimal("-14758.35")},
                {"trans_date": "2026-07-28", "trans_date_br": "28/07/2026", "history": "Recebimento Castan Apoio", "amount": Decimal("49017.27"), "balance": Decimal("34258.92")},
                {"trans_date": "2026-07-30", "trans_date_br": "30/07/2026", "history": "Pagamento Q-Max", "amount": Decimal("-600.00"), "balance": Decimal("33658.92")},
            ]
        }

        # Ledger contains corresponding items
        # Notice the N:1 DARF match: CSRF 106,21 (Credit) + INSS 1.736,02 (Credit)
        ledger_txs = [
            {"id": "l1", "trans_date": "2026-07-01", "history": "TARIFA BANCARIA", "trans_type": "CREDIT", "amount": Decimal("5.19")},
            {"id": "l2", "trans_date": "2026-07-02", "history": "RECEBIMENTO CLIENTE CASTAN APOIO", "trans_type": "DEBIT", "amount": Decimal("24860.40")},
            {"id": "l3", "trans_date": "2026-07-06", "history": "PAGAMENTO FORNECEDORES DIVERSOS", "trans_type": "CREDIT", "amount": Decimal("14045.99")},
            {"id": "l4", "trans_date": "2026-07-10", "history": "PAGTO TRIBUTOS E FORNECEDORES", "trans_type": "CREDIT", "amount": Decimal("61420.83")},
            {"id": "l5", "trans_date": "2026-07-15", "history": "SANEP PAGTO AGUA", "trans_type": "CREDIT", "amount": Decimal("254.83")},
            {"id": "l6", "trans_date": "2026-07-16", "history": "RECEBIMENTO CASTAN APOIO", "trans_type": "DEBIT", "amount": Decimal("24089.23")},
            {"id": "l7", "trans_date": "2026-07-17", "history": "PAGTO TRIBUTOS INDAIATUBA", "trans_type": "CREDIT", "amount": Decimal("8662.55")},
            # N:1 match here:
            {"id": "l8_csrf", "trans_date": "2026-07-20", "history": "CSRF A RECOLHER", "trans_type": "CREDIT", "amount": Decimal("106.21")},
            {"id": "l8_inss", "trans_date": "2026-07-20", "history": "INSS A RECOLHER", "trans_type": "CREDIT", "amount": Decimal("1736.02")},
            {"id": "l8_forn", "trans_date": "2026-07-20", "history": "PAGAMENTO FORNECEDORES", "trans_type": "CREDIT", "amount": Decimal("24527.82")},
            {"id": "l9", "trans_date": "2026-07-24", "history": "DARF MENSAL", "trans_type": "CREDIT", "amount": Decimal("6820.10")},
            {"id": "l10", "trans_date": "2026-07-27", "history": "RECEBIMENTO E PAGAMENTO", "trans_type": "CREDIT", "amount": Decimal("6744.61")},
            {"id": "l11", "trans_date": "2026-07-28", "history": "RECEBIMENTO CASTAN APOIO", "trans_type": "DEBIT", "amount": Decimal("49017.27")},
            {"id": "l12", "trans_date": "2026-07-30", "history": "PAGAMENTO Q-MAX", "trans_type": "CREDIT", "amount": Decimal("600.00")},
        ]

        res = run_bank_reconciliation(
            bank_statement=bank_statement,
            ledger_transactions=ledger_txs,
            ledger_initial_balance=Decimal("60616.17"),
            ledger_final_balance=Decimal("49667.69"),
            account_code="1.1.1.02.000003 – Banco Itaú Unibanco",
            company_name="VEGA INDL E MERCANTIL DE PRODUTOS ALIMENTÍCIOS LTDA."
        )

        # 1. Saldos check
        self.assertEqual(res["saldos"]["initial"]["difference"], "0.00")
        self.assertEqual(res["saldos"]["final"]["difference"], "0.00")
        self.assertEqual(res["saldos"]["status"], "OK")

        # 2. Movimentações check
        # All 13 bank items should be reconciled (100%)
        self.assertEqual(res["movements_summary"]["conciliated_items"], 13)
        self.assertEqual(res["movements_summary"]["pending_items"], 0)

        # 3. Check that the DARF 1.842,23 was matched to CSRF (106,21) + INSS (1736,02)
        darf_match = [m for m in res["movements"] if m["amount"] == "1842.23"]
        self.assertTrue(len(darf_match) > 0)
        self.assertEqual(darf_match[0]["matched_type"], "AGRUPADO_N_1")
        self.assertIn("CSRF", darf_match[0]["notes"])
        self.assertIn("INSS", darf_match[0]["notes"])

        # 4. Final Position
        self.assertEqual(res["final_position"]["status"], "CONCILIADO")
        self.assertIn("Não identifiquei divergência financeira", res["final_position"]["conclusion"])

if __name__ == "__main__":
    unittest.main()
