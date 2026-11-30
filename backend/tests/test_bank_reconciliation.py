import unittest
import sys
from pathlib import Path
from decimal import Decimal

backend_dir = Path(__file__).resolve().parent.parent
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from app.engine.bank_extractor import parse_bank_number, categorize_bank_transaction
from app.engine.bank_reconciler import run_bank_reconciliation

class TestBankReconciliationEnhancements(unittest.TestCase):
    def test_parse_bank_number_signs(self):
        # Regular positive balances
        self.assertEqual(parse_bank_number("16.968,12"), Decimal("16968.12"))
        self.assertEqual(parse_bank_number("16.968,12 C"), Decimal("16968.12"))
        # Negative balances
        self.assertEqual(parse_bank_number("-16.968,12"), Decimal("-16968.12"))
        self.assertEqual(parse_bank_number("16.968,12-"), Decimal("-16968.12"))
        self.assertEqual(parse_bank_number("16.968,12 D"), Decimal("-16968.12"))

    def test_categorize_internal_sweeps(self):
        cat1 = categorize_bank_transaction("RES/APL APLIC AUT MAIS", Decimal("-100.00"))
        self.assertEqual(cat1, "APLICACAO_AUTOMATICA_INTERNA")

        cat2 = categorize_bank_transaction("APLICAÇÃO AUTOMÁTICA", Decimal("-500.00"))
        self.assertEqual(cat2, "APLICACAO_AUTOMATICA_INTERNA")

        # Rendimento should be recognized as RENDIMENTO or APLICACAO_RESGATE, NOT internal sweep
        cat3 = categorize_bank_transaction("REND PAGO APLIC AUT", Decimal("15.20"))
        self.assertNotEqual(cat3, "APLICACAO_AUTOMATICA_INTERNA")

    def test_daily_movements_and_sweep_matching(self):
        bank_stmt = {
            "bank_name": "Banco Itaú",
            "period": "01/09/2026 a 30/09/2026",
            "initial_balance": Decimal("16968.12"),
            "final_balance": Decimal("23385.94"),
            "transactions": [
                {
                    "trans_date": "2026-09-01",
                    "trans_date_br": "01/09/2026",
                    "history": "TED SISPAG TARIFA",
                    "amount": Decimal("-6.92"),
                    "category": "TARIFA_BANCARIA"
                },
                {
                    "trans_date": "2026-09-01",
                    "trans_date_br": "01/09/2026",
                    "history": "RES/APL APLIC AUT MAIS",
                    "amount": Decimal("6.92"),
                    "category": "APLICACAO_AUTOMATICA_INTERNA"
                },
                {
                    "trans_date": "2026-09-25",
                    "trans_date_br": "25/09/2026",
                    "history": "RECEBIMENTO CLIENTE XYZ",
                    "amount": Decimal("20000.00"),
                    "category": "RECEBIMENTO_CLIENTE"
                }
            ]
        }

        ledger_txs = [
            {
                "id": "1",
                "trans_date": "01/09/2026",
                "history": "PGTO TARIFA BANCARIA",
                "trans_type": "CREDIT",
                "amount": Decimal("6.92")
            },
            {
                "id": "2",
                "trans_date": "25/09/2026",
                "history": "REC DUPLICATA CLIENTE",
                "trans_type": "DEBIT",
                "amount": Decimal("20000.00")
            }
        ]

        result = run_bank_reconciliation(
            bank_statement=bank_stmt,
            ledger_transactions=ledger_txs,
            ledger_initial_balance=Decimal("16968.12"),
            ledger_final_balance=Decimal("36961.20"),
            account_code="1.1.1.02.000003",
            company_name="VERPAR SA"
        )

        self.assertIn("daily_movements", result)
        daily = result["daily_movements"]
        self.assertGreater(len(daily), 1)

        # Check that internal sweep is matched with result OK (Interno)
        sweep_items = [m for m in result["movements"] if m.get("matched_type") == "APLICACAO_INTERNA"]
        self.assertEqual(len(sweep_items), 1)
        self.assertEqual(sweep_items[0]["result"], "OK (Interno)")

if __name__ == "__main__":
    unittest.main()
