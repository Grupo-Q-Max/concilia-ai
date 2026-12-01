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
            self.assertIn("Fichas de Conciliação", wb.sheetnames)
            self.assertIn("Balancete", wb.sheetnames)
            self.assertIn("10001", wb.sheetnames)
            self.assertIn("20001", wb.sheetnames)

            # Verify clickable internal hyperlinks on Fichas de Conciliação and Balancete
            ws_idx = wb["Fichas de Conciliação"]
            self.assertEqual(ws_idx["C6"].hyperlink.target, "#'10001'!A1")
            self.assertEqual(ws_idx["C7"].hyperlink.target, "#'20001'!A1")
            self.assertIn("COUNTIF", str(ws_idx["G3"].value))

            ws_bal = wb["Balancete"]
            self.assertEqual(ws_bal["B6"].hyperlink.target, "#'10001'!A1")
            self.assertEqual(ws_bal["J6"].hyperlink.target, "#'10001'!A1")
            self.assertEqual(ws_bal["H6"].value, 130.0)
            self.assertEqual(ws_bal["H7"].value, -130.0)

            # Verify live formulas and return links inside individual Ficha tab
            ws = wb["10001"]
            self.assertEqual(ws["B2"].hyperlink.target, "#'Fichas de Conciliação'!A1")
            self.assertEqual(ws["C4"].value, "='Capa'!D5")
            self.assertIn("D26", str(ws["C9"].value))
            self.assertIn("E26", str(ws["C9"].value))
            self.assertEqual(ws["D23"].value, "=SUM(D12:D22)")
            self.assertEqual(ws["E23"].value, "=SUM(E12:E22)")
            self.assertIn("'Balancete'!H6", str(ws["D25"].value))
            self.assertEqual(ws["D26"].value, "=ROUND(D24-D25,2)")
            self.assertEqual(ws["E26"].value, "=ROUND(E24-E25,2)")

        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    def test_parse_compact_balancete_short_mask_two_row_header_and_dc_col(self):
        """
        Tests a compact balancete with:
        - 4-digit analytical mask (1.1.1.01.0001) instead of 6-digit
        - 2-row merged header
        - Separate D/C indicator column
        - Million-real values (1.234.567,89)
        - Repeated 'SISTEMA LICENCIADO' page footer between pages
        """
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Balancete"
        ws["A1"] = "ASSOCIACAO DO PARQUE LOGISTICO"
        ws["A2"] = "CNPJ: 12.345.678/0001-90"
        ws["A3"] = "Período: 01/01/2026 - 30/09/2026"
        # Two-row header
        ws.append([])
        ws.append(["Código", "Conta", "Descrição", "Saldo", "Movimento", "", "Saldo", "D/C"])
        ws.append(["", "", "", "Anterior", "Débito", "Crédito", "Atual", ""])
        # Accounts (4-digit leaf mask)
        ws.append(["", "1", "ATIVO", "1.000.000,00", "300.000,00", "65.432,11", "1.234.567,89", "D"])
        ws.append(["", "1.1", "ATIVO CIRCULANTE", "1.000.000,00", "300.000,00", "65.432,11", "1.234.567,89", "D"])
        ws.append(["", "1.1.1", "DISPONIVEL", "1.000.000,00", "300.000,00", "65.432,11", "1.234.567,89", "D"])
        ws.append(["", "1.1.1.01", "BANCOS", "1.000.000,00", "300.000,00", "65.432,11", "1.234.567,89", "D"])
        ws.append(["101", "1.1.1.01.0001", "BANCO ITAU C/C", "1.000.000,00", "300.000,00", "65.432,11", "1.234.567,89", "D"])
        # Page break footer that previously caused premature break!
        ws.append(["SISTEMA LICENCIADO PARA CONTABILIDADE XYZ - PAGINA 1"])
        ws.append(["", "2", "PASSIVO", "1.000.000,00", "65.432,11", "300.000,00", "1.234.567,89", "C"])
        ws.append(["", "2.1", "PASSIVO CIRCULANTE", "1.000.000,00", "65.432,11", "300.000,00", "1.234.567,89", "C"])
        ws.append(["", "2.1.1", "OBRIGACOES", "1.000.000,00", "65.432,11", "300.000,00", "1.234.567,89", "C"])
        ws.append(["", "2.1.1.01", "FORNECEDORES", "1.000.000,00", "65.432,11", "300.000,00", "1.234.567,89", "C"])
        ws.append(["201", "2.1.1.01.0001", "FORNECEDORES DIVERSOS", "1.000.000,00", "65.432,11", "300.000,00", "1.234.567,89", "C"])

        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
            tmp_path = tmp.name

        try:
            wb.save(tmp_path)
            parsed = parse_qmax_balance_sheet(tmp_path)
            self.assertEqual(parsed["metadata"]["cnpj"], "12.345.678/0001-90")
            self.assertEqual(parsed["metadata"]["period"], "01/01/2026 - 30/09/2026")
            self.assertEqual(len(parsed["analytical_accounts"]), 2)
            by_code = {a["code"]: a for a in parsed["analytical_accounts"]}
            self.assertIn("101", by_code)
            self.assertIn("201", by_code)
            self.assertAlmostEqual(by_code["101"]["final_balance"], 1234567.89, places=2)
            self.assertAlmostEqual(by_code["201"]["final_balance"], -1234567.89, places=2)
            self.assertTrue(parsed["summary"]["is_balanced"])
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    def test_parse_multisheet_and_leading_zero_classification(self):
        """Tests workbook where Balancete is on Sheet 2 and classifications use leading zeros (01.01.01.001)."""
        wb = openpyxl.Workbook()
        ws_cover = wb.active
        ws_cover.title = "Capa"
        ws_cover["A1"] = "Resumo"

        ws_bal = wb.create_sheet(title="Balancete")
        ws_bal["A1"] = "EMPRESA ZEROS LTDA"
        ws_bal["A2"] = "01/01/2026 a 30/09/2026"
        ws_bal.append(["Classificação", "Descrição da Conta", "Saldo Anterior", "Débito", "Crédito", "Saldo Atual"])
        ws_bal.append(["01", "ATIVO", 0, 500, 0, "500,00D"])
        ws_bal.append(["01.01", "CIRCULANTE", 0, 500, 0, "500,00D"])
        ws_bal.append(["01.01.01", "CAIXA", 0, 500, 0, "500,00D"])
        ws_bal.append(["01.01.01.001", "CAIXA MATRIZ", 0, 500, 0, "500,00D"])
        ws_bal.append(["02", "PASSIVO", 0, 0, 500, "500,00C"])
        ws_bal.append(["02.01", "CIRCULANTE", 0, 0, 500, "500,00C"])
        ws_bal.append(["02.01.01", "OBRIGACOES", 0, 0, 500, "500,00C"])
        ws_bal.append(["02.01.01.001", "CONTAS A PAGAR", 0, 0, 500, "500,00C"])

        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
            tmp_path = tmp.name

        try:
            wb.save(tmp_path)
            parsed = parse_qmax_balance_sheet(tmp_path)
            self.assertEqual(len(parsed["analytical_accounts"]), 2)
            groups = {a["group"] for a in parsed["analytical_accounts"]}
            self.assertEqual(groups, {1, 2})
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    def test_parse_semicolon_csv_balancete(self):
        """Tests Brazilian semicolon-separated CSV balancete with 3-digit leaf mask."""
        csv_content = (
            "EMPRESA CSV LTDA;CNPJ: 11.222.333/0001-44;01/01/2026 - 30/09/2026;;;\n"
            "Código;Classificação;Descrição;Saldo Anterior;Débito;Crédito;Saldo Atual\n"
            ";1;ATIVO;0,00;250,50;0,00;250,50D\n"
            ";1.1;CIRCULANTE;0,00;250,50;0,00;250,50D\n"
            "10;1.1.001;CAIXA GERAL;0,00;250,50;0,00;250,50D\n"
            ";2;PASSIVO;0,00;0,00;250,50;250,50C\n"
            ";2.1;CIRCULANTE;0,00;0,00;250,50;250,50C\n"
            "20;2.1.001;CAPITAL SOCIAL;0,00;0,00;250,50;250,50C\n"
        )
        with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", encoding="utf-8", delete=False) as tmp:
            tmp.write(csv_content)
            tmp_path = tmp.name

        try:
            parsed = parse_qmax_balance_sheet(tmp_path)
            self.assertEqual(len(parsed["analytical_accounts"]), 2)
            by_code = {a["code"]: a for a in parsed["analytical_accounts"]}
            self.assertAlmostEqual(by_code["10"]["final_balance"], 250.50, places=2)
            self.assertAlmostEqual(by_code["20"]["final_balance"], -250.50, places=2)
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    def test_export_edited_first_history_and_many_custom_rows(self):
        """Verifies edited first-row history and >11 custom rows expand formulas dynamically in Excel."""
        items = [
            {"id": f"i{i}", "date": "31/10/2026", "description": f"HISTÓRICO PERSONALIZADO {i}", "debit": 0.0, "credit": 100.0}
            for i in range(1, 14)  # 13 rows (> 11 default)
        ]
        project_data = {
            "metadata": {"company_name": "EMPRESA HISTORICO", "cnpj": "00.000.000/0001-00", "period": "01/01/2026 - 31/10/2026"},
            "accounts": [{
                "code": "501", "classification": "2.1.1.01.000001", "description": "OBRIGACOES",
                "final_balance": -1300.0, "indicator": "C", "is_analytical": True, "group": 2
            }],
            "fichas": [{
                "code": "501", "classification": "2.1.1.01.000001", "description": "OBRIGACOES",
                "balance_sheet_balance": -1300.0, "indicator": "C",
                "items": items, "documents": [], "observations": "13 linhas conferidas"
            }],
        }
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
            out_path = tmp.name
        try:
            export_balance_sheet_map_to_excel(project_data, out_path)
            wb = openpyxl.load_workbook(out_path, data_only=False)
            ws = wb["501"]
            self.assertEqual(ws["C12"].value, "HISTÓRICO PERSONALIZADO 1")
            self.assertEqual(ws["C24"].value, "HISTÓRICO PERSONALIZADO 13")
            # SOMA shifts to row 25 (=SUM(E12:E24)), CONFERÊNCIA to row 28, DOC SUPORTE to row 30
            self.assertEqual(ws["E25"].value, "=SUM(E12:E24)")
            self.assertEqual(ws["E28"].value, "=ROUND(E26-E27,2)")
            self.assertIn("D28", str(ws["C9"].value))
            self.assertIn("C30", str(ws["C9"].value))
        finally:
            if os.path.exists(out_path):
                os.remove(out_path)

if __name__ == "__main__":
    unittest.main()
