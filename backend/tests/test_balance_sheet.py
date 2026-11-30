import unittest
import os
import sys
import tempfile
from pathlib import Path
import openpyxl
from decimal import Decimal

backend_dir = Path(__file__).resolve().parent.parent
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from app.engine.balance_sheet_parser import parse_currency, is_analytical_account, parse_qmax_balance_sheet
from app.engine.balance_sheet_exporter import export_balance_sheet_map_to_excel

class TestBalanceSheetEngine(unittest.TestCase):
    def test_parse_currency(self):
        self.assertEqual(parse_currency("1.234,56"), Decimal("1234.56"))
        self.assertEqual(parse_currency("-500,25"), Decimal("-500.25"))
        self.assertEqual(parse_currency("1234.56"), Decimal("1234.56"))
        self.assertEqual(parse_currency(100), Decimal("100.0"))
        self.assertEqual(parse_currency(""), Decimal("0.0"))

    def test_is_analytical_account(self):
        # Format X.X.X.XX.XXXXXX has 6 digits at the end
        self.assertTrue(is_analytical_account("1.1.1.01.000001"))
        self.assertTrue(is_analytical_account("2.1.5.01.000006"))
        self.assertFalse(is_analytical_account("1.1"))
        self.assertFalse(is_analytical_account("1.1.1.01"))
        self.assertFalse(is_analytical_account("1"))

    def test_export_balance_sheet_map_to_excel(self):
        project_data = {
            "metadata": {
                "company_name": "EMPRESA TESTE LTDA",
                "cnpj": "12.345.678/0001-90",
                "period": "01/01/2025 - 31/12/2025",
                "preparer": "Analista Teste",
                "reviewer": "Supervisor Teste",
                "reconciliation_date": "31/12/2025",
                "review_date": "31/12/2025"
            },
            "general_info": {
                "activities": "Atividades de contabilidade",
                "general_notes": "Fechamento sem ressalvas"
            },
            "partners": [
                {"name": "Sócio 1", "cpf": "111.222.333-44", "quotas": 5000},
                {"name": "Sócio 2", "cpf": "555.666.777-88", "quotas": 5000}
            ],
            "accounts": [
                {
                    "code": "10001",
                    "classification": "1.1.1.01.000001",
                    "description": "CAIXA GERAL",
                    "initial_balance": 100.0,
                    "debit": 50.0,
                    "credit": 20.0,
                    "final_balance": 130.0,
                    "indicator": "D",
                    "is_analytical": True,
                    "group": 1
                },
                {
                    "code": "20001",
                    "classification": "2.1.1.01.000001",
                    "description": "FORNECEDORES NACIONAIS",
                    "initial_balance": -200.0,
                    "debit": 100.0,
                    "credit": 30.0,
                    "final_balance": -130.0,
                    "indicator": "C",
                    "is_analytical": True,
                    "group": 2
                }
            ],
            "fichas": [
                {
                    "code": "10001",
                    "classification": "1.1.1.01.000001",
                    "description": "CAIXA GERAL",
                    "balance_sheet_balance": 130.0,
                    "indicator": "D",
                    "items": [
                        {"id": "1", "date": "31/12/2025", "description": "SALDO CONFORME DOC. SUPORTE", "debit": 130.0, "credit": 0.0}
                    ],
                    "documents": [{"id": "d1", "name": "termo_contagem_caixa.pdf", "size": 1024}]
                },
                {
                    "code": "20001",
                    "classification": "2.1.1.01.000001",
                    "description": "FORNECEDORES NACIONAIS",
                    "balance_sheet_balance": -130.0,
                    "indicator": "C",
                    "items": [
                        {"id": "1", "date": "31/12/2025", "description": "SALDO CONFORME DOC. SUPORTE", "debit": 0.0, "credit": 130.0}
                    ],
                    "documents": []
                }
            ],
            "ocorrencias": {},
            "checklist": {}
        }

        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
            tmp_path = tmp.name

        try:
            export_balance_sheet_map_to_excel(project_data, tmp_path)
            self.assertTrue(os.path.exists(tmp_path))
            self.assertGreater(os.path.getsize(tmp_path), 5000)

            wb = openpyxl.load_workbook(tmp_path, data_only=False)
            self.assertIn("Capa", wb.sheetnames)
            self.assertIn("Índice de Fichas", wb.sheetnames)
            self.assertIn("Balancete", wb.sheetnames)
            self.assertTrue(any("10001" in name for name in wb.sheetnames))
            self.assertTrue(any("20001" in name for name in wb.sheetnames))

            # Verify that formula is present in Ficha
            ficha_sheet_name = [s for s in wb.sheetnames if "10001" in s][0]
            ws = wb[ficha_sheet_name]
            # Check SOMA row has SUM formula
            has_sum_formula = False
            for row in ws.iter_rows(values_only=False):
                for cell in row:
                    if isinstance(cell.value, str) and "=SUM(" in cell.value:
                        has_sum_formula = True
                        break
            self.assertTrue(has_sum_formula)

        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

if __name__ == "__main__":
    unittest.main()
