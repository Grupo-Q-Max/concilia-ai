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

    def _build_protheus_xml(self, rows, balance_col_header="Saldo atual", data_ini="01/10/2026", data_fim="31/10/2026"):
        """Helper to build a realistic TOTVS Protheus Excel 2003 XML SpreadsheetML string."""
        row_xml_parts = [
            f"""<Row ss:Index="7">
<Cell ss:Index="1"><Data ss:Type="String"><![CDATA[Conta]]></Data></Cell>
<Cell ss:Index="2"><Data ss:Type="String"><![CDATA[Descricao]]></Data></Cell>
<Cell ss:Index="3"><Data ss:Type="String"><![CDATA[Saldo anterior]]></Data></Cell>
<Cell ss:Index="4"><Data ss:Type="String"><![CDATA[Debito]]></Data></Cell>
<Cell ss:Index="5"><Data ss:Type="String"><![CDATA[Credito]]></Data></Cell>
<Cell ss:Index="6"><Data ss:Type="String"><![CDATA[Mov  periodo]]></Data></Cell>
<Cell ss:Index="7"><Data ss:Type="String"><![CDATA[{balance_col_header}]]></Data></Cell>
</Row>"""
        ]
        for idx, (conta, desc, ant, deb, cred, mov, atu) in enumerate(rows, start=8):
            row_xml_parts.append(
                f"""<Row ss:Index="{idx}">
<Cell ss:Index="1"><Data ss:Type="String"><![CDATA[{conta}]]></Data></Cell>
<Cell ss:Index="2"><Data ss:Type="String"><![CDATA[{desc}]]></Data></Cell>
<Cell ss:Index="3"><Data ss:Type="Number">{ant}</Data></Cell>
<Cell ss:Index="4"><Data ss:Type="Number">{deb}</Data></Cell>
<Cell ss:Index="5"><Data ss:Type="Number">{cred}</Data></Cell>
<Cell ss:Index="6"><Data ss:Type="Number">{mov}</Data></Cell>
<Cell ss:Index="7"><Data ss:Type="Number">{atu}</Data></Cell>
</Row>"""
            )
        # Add repeated page header + footer totals with sparse ss:Index cells
        row_xml_parts.append(
            f"""<Row>
<Cell ss:Index="1"><Data ss:Type="String"><![CDATA[Conta]]></Data></Cell>
<Cell ss:Index="2"><Data ss:Type="String"><![CDATA[Descricao]]></Data></Cell>
<Cell ss:Index="7"><Data ss:Type="String"><![CDATA[{balance_col_header}]]></Data></Cell>
</Row>
<Row>
<Cell ss:Index="1"><Data ss:Type="String"><![CDATA[T O T A I S  D O  P E R I O D O: ]]></Data></Cell>
</Row>
<Row>
<Cell ss:Index="4"><Data ss:Type="Number">10000</Data></Cell>
<Cell ss:Index="5"><Data ss:Type="Number">10000</Data></Cell>
<Cell ss:Index="6"><Data ss:Type="Number">0</Data></Cell>
</Row>"""
        )
        return f"""<?xml version="1.0" encoding="UTF-8" ?>
<?mso-application progid="Excel.Sheet"?>
<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">
<Worksheet ss:Name="Parametros">
<Table>
<Row ss:Index="9">
<Cell ss:Index="1"><Data ss:Type="String"><![CDATA[Pergunta 01 : Data Inicial ?]]></Data></Cell>
<Cell ss:Index="2"><Data ss:Type="String"><![CDATA[{data_ini}]]></Data></Cell>
</Row>
<Row ss:Index="10">
<Cell ss:Index="1"><Data ss:Type="String"><![CDATA[Pergunta 02 : Data Final ?]]></Data></Cell>
<Cell ss:Index="2"><Data ss:Type="String"><![CDATA[{data_fim}]]></Data></Cell>
</Row>
</Table>
</Worksheet>
<Worksheet ss:Name="01-0101 - Balancete de Verific">
<Table>
{"".join(row_xml_parts)}
</Table>
</Worksheet>
</Workbook>"""

    def test_parse_dywidag_dual_xml_and_export(self):
        """Tests DYWIDAG dual-file XML parser (Completo + Analítico, Saldo Base alias, mixed depths) and Excel export."""
        from app.engine.balance_sheet_parser import parse_dywidag_balance_sheets

        completo_rows = [
            ("1", "ATIVO", 1000.0, 500.0, 200.0, 300.0, 1300.0),
            ("1.1", "ATIVO CIRCULANTE", 1000.0, 500.0, 200.0, 300.0, 1300.0),
            ("1.1.01.01.001", "CAIXA ZERADO", 0.0, 100.0, 100.0, 0.0, 0.0),
            ("1.1.01.01.002", "CAIXA - MATRIZ", 200.0, 100.0, 0.0, 100.0, 300.0),
            ("1.1.02.01.001.0001", "CLIENTES NACIONAIS", 800.0, 300.0, 100.0, 200.0, 1000.0),
            ("2", "PASSIVO", -1000.0, 0.0, 300.0, -300.0, -1300.0),
            ("2.1", "PASSIVO CIRCULANTE", -1000.0, 0.0, 300.0, -300.0, -1300.0),
            ("2.1.01.01.001.0001", "FORNECEDORES NACIONAIS", -1000.0, 0.0, 300.0, -300.0, -1300.0),
            ("3", "RECEITAS", 0.0, 0.0, 500.0, -500.0, -500.0),
            ("3.1.01.01.001", "RECEITA DE VENDAS", 0.0, 0.0, 500.0, -500.0, -500.0),
        ]
        analitico_rows = [
            ("1.1.01.01.001", "CAIXA ZERADO", 0.0, 100.0, 100.0, 0.0, 0.0),
            ("1.1.01.01.002", "CAIXA - MATRIZ", 200.0, 100.0, 0.0, 100.0, 300.0),
            ("1.1.02.01.001.0001", "CLIENTES NACIONAIS", 800.0, 300.0, 100.0, 200.0, 1000.0),
            ("2.1.01.01.001.0001", "FORNECEDORES NACIONAIS", -1000.0, 0.0, 300.0, -300.0, -1300.0),
            ("3.1.01.01.001", "RECEITA DE VENDAS", 0.0, 0.0, 500.0, -500.0, -500.0),
        ]

        comp_xml = self._build_protheus_xml(completo_rows, balance_col_header="Saldo atual")
        ana_xml = self._build_protheus_xml(analitico_rows, balance_col_header="Saldo base")

        with tempfile.NamedTemporaryFile(mode="w", suffix=".xml", encoding="utf-8", delete=False) as f1:
            f1.write(comp_xml)
            comp_path = f1.name
        with tempfile.NamedTemporaryFile(mode="w", suffix=".xml", encoding="utf-8", delete=False) as f2:
            f2.write(ana_xml)
            ana_path = f2.name
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as f3:
            out_xlsx = f3.name

        try:
            parsed = parse_dywidag_balance_sheets(comp_path, ana_path)
            self.assertEqual(parsed["metadata"]["company_name"], "DYWIDAG")
            self.assertEqual(parsed["metadata"]["period"], "01/10/2026 - 31/10/2026")
            self.assertEqual(parsed["metadata"]["source_mode"], "DYWIDAG")

            # Completo contains all 10 accounts (groups 1, 2, 3)
            self.assertEqual(len(parsed["accounts"]), 10)
            # Analytical G1/G2 contains 4 accounts (including the 0-balance one; 3 non-zero)
            ana_codes = [a["code"] for a in parsed["analytical_accounts"]]
            self.assertEqual(
                ana_codes,
                ["1.1.01.01.001", "1.1.01.01.002", "1.1.02.01.001.0001", "2.1.01.01.001.0001"],
            )
            by_code = {a["code"]: a for a in parsed["analytical_accounts"]}
            self.assertAlmostEqual(by_code["1.1.01.01.002"]["final_balance"], 300.0, places=2)
            self.assertAlmostEqual(by_code["1.1.02.01.001.0001"]["final_balance"], 1000.0, places=2)
            self.assertAlmostEqual(by_code["2.1.01.01.001.0001"]["final_balance"], -1300.0, places=2)
            self.assertEqual(by_code["2.1.01.01.001.0001"]["indicator"], "C")
            self.assertTrue(parsed["summary"]["is_balanced"])

            # Export to Excel and verify dotted tabs + clickable hyperlinks + zero-balance skipped
            project_data = {
                "metadata": parsed["metadata"],
                "accounts": parsed["accounts"],
                "fichas": [
                    {
                        "code": a["code"],
                        "classification": a["classification"],
                        "description": a["description"],
                        "balance_sheet_balance": a["final_balance"],
                        "indicator": a["indicator"],
                        "items": [],
                        "documents": [],
                    }
                    for a in parsed["analytical_accounts"]
                ],
            }
            export_balance_sheet_map_to_excel(project_data, out_xlsx)
            wb = openpyxl.load_workbook(out_xlsx, data_only=False)
            self.assertIn("1.1.01.01.002", wb.sheetnames)
            self.assertIn("1.1.02.01.001.0001", wb.sheetnames)
            self.assertIn("2.1.01.01.001.0001", wb.sheetnames)
            # Zero-balance account must NOT get a ficha tab
            self.assertNotIn("1.1.01.01.001", wb.sheetnames)

            ws_bal = wb["Balancete"]
            # Find row for 1.1.01.01.002 and verify hyperlink points to its tab
            found_link = False
            for r in range(6, ws_bal.max_row + 1):
                if ws_bal.cell(r, 3).value == "1.1.01.01.002":
                    hl = ws_bal.cell(r, 10).hyperlink
                    self.assertIsNotNone(hl)
                    hl_dest = (hl.location or "") + (hl.target or "")
                    self.assertIn("1.1.01.01.002", hl_dest)
                    found_link = True
                    break
            self.assertTrue(found_link)
        finally:
            for p in (comp_path, ana_path, out_xlsx):
                if os.path.exists(p):
                    os.remove(p)

    def test_upload_dywidag_api_endpoint(self):
        """Tests POST /api/balance-sheet/upload-dywidag via FastAPI TestClient."""
        from fastapi.testclient import TestClient
        from app.main import app
        from tests.support import auth_headers, create_test_user

        comp_xml = self._build_protheus_xml(
            [
                ("1", "ATIVO", 0.0, 500.0, 0.0, 500.0, 500.0),
                ("1.1.01.01.002", "CAIXA - MATRIZ", 0.0, 500.0, 0.0, 500.0, 500.0),
                ("2", "PASSIVO", 0.0, 0.0, 500.0, -500.0, -500.0),
                ("2.1.01.01.001", "FORNECEDORES", 0.0, 0.0, 500.0, -500.0, -500.0),
            ],
            balance_col_header="Saldo base",
        )
        ana_xml = self._build_protheus_xml(
            [
                ("1.1.01.01.002", "CAIXA - MATRIZ", 0.0, 500.0, 0.0, 500.0, 500.0),
                ("2.1.01.01.001", "FORNECEDORES", 0.0, 0.0, 500.0, -500.0, -500.0),
            ],
            balance_col_header="Saldo base",
        )

        client = TestClient(app, headers=auth_headers(create_test_user()))
        resp = client.post(
            "/api/balance-sheet/upload-dywidag",
            files={
                "completo_file": ("COMPLETO_DYWIDAG.xml", comp_xml.encode("utf-8"), "application/xml"),
                "analitico_file": ("ANALITICO_DYWIDAG.xml", ana_xml.encode("utf-8"), "application/xml"),
            },
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertEqual(data["metadata"]["source_mode"], "DYWIDAG")
        self.assertEqual(data["metadata"]["period"], "01/10/2026 - 31/10/2026")
        self.assertEqual(len(data["accounts"]), 4)
        self.assertEqual(len(data["analytical_accounts"]), 2)

    def test_non_dot_aligned_hierarchy_marks_synthetics_correctly(self):
        """Ensures masks like 1.1.1 -> 1.1.10.1 -> 1.1.10.100.000 mark 1.1.1, 1.1.10.1 and 1.1.10.2 as synthetic."""
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["IGREJA EVANGELICA TESTE", "", "", "", "", "", ""])
        ws.append(["CNPJ: 22.779.787/0001-74", "01/01/2026 - 30/09/2026"])
        ws.append(["Código", "Classificação", "Descrição da Conta", "Saldo Anterior", "Débito", "Crédito", "Saldo Atual"])
        ws.append([1, "1", "ATIVO", 0.0, 1000.0, 0.0, 1000.0])
        ws.append([2, "1.1", "ATIVO CIRCULANTE", 0.0, 1000.0, 0.0, 1000.0])
        ws.append([3, "1.1.1", "DISPONÍVEL", 0.0, 1000.0, 0.0, 1000.0])
        ws.append([4, "1.1.10.1", "CAIXA", 0.0, 400.0, 0.0, 400.0])
        ws.append([5, "1.1.10.100.000", "CAIXA - SP", 0.0, 150.0, 0.0, 150.0])
        ws.append([10048, "1.1.10.100.001", "CAIXA - FUNDO BOTUCATU", 0.0, 250.0, 0.0, 250.0])
        ws.append([7, "1.1.10.2", "BANCOS CONTA MOVIMENTO", 0.0, 600.0, 0.0, 600.0])
        ws.append([537, "1.1.10.200.000", "BANCO CAIXA", 0.0, 200.0, 0.0, 200.0])
        ws.append([10052, "1.1.10.200.002", "BANCO CORA", 0.0, 400.0, 0.0, 400.0])
        ws.append([149, "2", "PASSIVO", 0.0, 0.0, 1000.0, -1000.0])
        ws.append([150, "2.1", "PASSIVO CIRCULANTE", 0.0, 0.0, 1000.0, -1000.0])
        ws.append([152, "2.1.10.1", "EMPRÉSTIMOS", 0.0, 0.0, 1000.0, -1000.0])
        ws.append([153, "2.1.10.100.000", "EMPRÉSTIMO BANCO X", 0.0, 0.0, 1000.0, -1000.0])

        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
            tmp_path = tmp.name
        try:
            wb.save(tmp_path)
            parsed = parse_qmax_balance_sheet(tmp_path)
            ana_classes = {a["classification"] for a in parsed["analytical_accounts"]}
            # Synthetics MUST NOT be analytical
            self.assertNotIn("1.1.1", ana_classes)
            self.assertNotIn("1.1.10.1", ana_classes)
            self.assertNotIn("1.1.10.2", ana_classes)
            self.assertNotIn("2.1.10.1", ana_classes)
            # Only true leaf analytical accounts should be included
            self.assertEqual(
                ana_classes,
                {"1.1.10.100.000", "1.1.10.100.001", "1.1.10.200.000", "1.1.10.200.002", "2.1.10.100.000"},
            )
            self.assertTrue(parsed["summary"]["is_balanced"])
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    def test_saved_maps_3day_retention_extend_and_auto_purge(self):
        """Tests saving maps with 3-day TTL, updating, extending deadline (+3d), user isolation, auto-purge, and delete."""
        from fastapi.testclient import TestClient
        from app.main import app
        from tests.support import auth_headers, create_test_user
        from app.auth import create_access_token
        from app.database import get_connection

        client = TestClient(app, headers=auth_headers(create_test_user()))
        conn_seed = get_connection()
        try:
            with conn_seed:
                conn_seed.execute(
                    "INSERT OR REPLACE INTO users (id, name, email, password_hash, role, is_active, created_at) VALUES (?, ?, ?, ?, ?, 1, ?)",
                    ("user_map_test_a", "Analista A", "map_a@test.com", "hash", "ANALYST", "2026-01-01 00:00:00"),
                )
                conn_seed.execute(
                    "INSERT OR REPLACE INTO users (id, name, email, password_hash, role, is_active, created_at) VALUES (?, ?, ?, ?, ?, 1, ?)",
                    ("user_map_test_b", "Analista B", "map_b@test.com", "hash", "ANALYST", "2026-01-01 00:00:00"),
                )
        finally:
            conn_seed.close()

        user_a_token = create_access_token({"id": "user_map_test_a", "name": "Analista A", "email": "map_a@test.com", "role": "ANALYST", "password_hash": "hash"})
        user_b_token = create_access_token({"id": "user_map_test_b", "name": "Analista B", "email": "map_b@test.com", "role": "ANALYST", "password_hash": "hash"})
        headers_a = {"Authorization": f"Bearer {user_a_token}"}
        headers_b = {"Authorization": f"Bearer {user_b_token}"}

        sample_payload = {
            "filename": "COMPLETO_DYWIDAG.xml + ANALITICO_DYWIDAG.xml",
            "metadata": {"company_name": "DYWIDAG TESTE", "cnpj": "", "period": "01/10/2026 - 31/10/2026", "source_mode": "DYWIDAG"},
            "accounts": [
                {"code": "1.1.01.01.002", "classification": "1.1.01.01.002", "description": "CAIXA", "final_balance": 200.0, "indicator": "D", "is_analytical": True, "group": 1}
            ],
            "fichas": {
                "1.1.01.01.002": {
                    "code": "1.1.01.01.002", "classification": "1.1.01.01.002", "description": "CAIXA",
                    "balance_sheet_balance": 200.0, "indicator": "D",
                    "items": [{"id": "fixed_1", "date": "31/10/2026", "description": "SALDO", "debit": 0, "credit": 0}],
                    "documents": [], "observations": "",
                }
            },
            "selectedAccountCode": "1.1.01.01.002",
        }

        created_id = ""
        expired_id = ""
        try:
            # 1. Create saved map (default 3-day TTL ~ 72 hours)
            r_create = client.post("/api/balance-sheet/maps", json=sample_payload, headers=headers_a)
            self.assertEqual(r_create.status_code, 200, r_create.text)
            created = r_create.json()
            created_id = created["id"]
            self.assertEqual(created["company_name"], "DYWIDAG TESTE")
            self.assertEqual(created["fichas_count"], 1)
            self.assertEqual(created["reconciled_count"], 0)
            self.assertEqual(created["extensions_count"], 0)
            self.assertGreater(created["hours_remaining"], 70.0)
            self.assertLessEqual(created["hours_remaining"], 72.1)
            orig_expires = created["expires_at"]

            # 2. User B must NOT see or access User A's map
            r_list_b = client.get("/api/balance-sheet/maps", headers=headers_b)
            self.assertEqual(r_list_b.status_code, 200)
            self.assertFalse(any(m["id"] == created_id for m in r_list_b.json()))
            r_get_b = client.get(f"/api/balance-sheet/maps/{created_id}", headers=headers_b)
            self.assertEqual(r_get_b.status_code, 403)

            # 3. Update map (reconcile the ficha) -> expires_at MUST stay preserved
            updated_payload = dict(sample_payload)
            updated_payload["id"] = created_id
            updated_payload["fichas"] = {
                "1.1.01.01.002": {
                    "code": "1.1.01.01.002", "classification": "1.1.01.01.002", "description": "CAIXA",
                    "balance_sheet_balance": 200.0, "indicator": "D",
                    "items": [{"id": "fixed_1", "date": "31/10/2026", "description": "CONFERIDO", "debit": 200.0, "credit": 0.0}],
                    "documents": [], "observations": "Conferido com extrato",
                }
            }
            r_upd = client.post("/api/balance-sheet/maps", json=updated_payload, headers=headers_a)
            self.assertEqual(r_upd.status_code, 200)
            upd = r_upd.json()
            self.assertEqual(upd["reconciled_count"], 1)
            self.assertEqual(upd["expires_at"], orig_expires)

            # 4. Extend deadline by +3 days -> hours_remaining jumps to ~144h and extensions_count == 1
            r_ext = client.post(f"/api/balance-sheet/maps/{created_id}/extend", json={"days": 3}, headers=headers_a)
            self.assertEqual(r_ext.status_code, 200, r_ext.text)
            ext = r_ext.json()
            self.assertEqual(ext["extensions_count"], 1)
            self.assertEqual(ext["extended_days"], 3)
            self.assertGreater(ext["hours_remaining"], 142.0)

            # 5. Create another map and backdate its expires_at to the past -> listing auto-purges it
            r_create2 = client.post("/api/balance-sheet/maps", json=sample_payload, headers=headers_a)
            self.assertEqual(r_create2.status_code, 200)
            expired_id = r_create2.json()["id"]
            conn = get_connection()
            try:
                with conn:
                    conn.execute(
                        "UPDATE balance_sheet_maps SET expires_at = ? WHERE id = ?",
                        ("2020-01-01T00:00:00Z", expired_id),
                    )
            finally:
                conn.close()

            r_list_a = client.get("/api/balance-sheet/maps", headers=headers_a)
            self.assertEqual(r_list_a.status_code, 200)
            ids_a = [m["id"] for m in r_list_a.json()]
            self.assertIn(created_id, ids_a)
            self.assertNotIn(expired_id, ids_a)

            # 6. Delete active map cleanly
            r_del = client.delete(f"/api/balance-sheet/maps/{created_id}", headers=headers_a)
            self.assertEqual(r_del.status_code, 200)
            self.assertTrue(r_del.json()["success"])
            created_id = ""
        finally:
            conn = get_connection()
            try:
                with conn:
                    for mid in (created_id, expired_id):
                        if mid:
                            conn.execute("DELETE FROM balance_sheet_maps WHERE id = ?", (mid,))
                    conn.execute("DELETE FROM users WHERE id IN ('user_map_test_a', 'user_map_test_b')")
            finally:
                conn.close()

    def test_chunked_export_session_excel_and_zip(self):
        """
        Verifies the staged/chunked export session endpoints:
        - init accepts lightweight JSON (without base64 documents)
        - documents accepts multipart binary batches and rejects other users (403)
        - finalize?format=excel embeds OLE objects inside the generated .xlsx
        - finalize?format=zip includes both the .xlsx (with OLE) and documentos_suporte/ files
        """
        import io
        import zipfile
        from fastapi.testclient import TestClient
        from app.main import app
        from app.database import init_db, get_connection
        from app.auth import create_access_token

        init_db()
        client = TestClient(app)

        conn_seed = get_connection()
        try:
            with conn_seed:
                conn_seed.execute(
                    "INSERT OR REPLACE INTO users (id, name, email, password_hash, role, is_active, created_at) VALUES (?, ?, ?, ?, ?, 1, ?)",
                    ("user_exp_a", "Exp A", "exp_a@test.com", "hash", "ANALYST", "2026-01-01 00:00:00"),
                )
                conn_seed.execute(
                    "INSERT OR REPLACE INTO users (id, name, email, password_hash, role, is_active, created_at) VALUES (?, ?, ?, ?, ?, 1, ?)",
                    ("user_exp_b", "Exp B", "exp_b@test.com", "hash", "ANALYST", "2026-01-01 00:00:00"),
                )
        finally:
            conn_seed.close()

        headers_a = {"Authorization": f"Bearer {create_access_token({'id': 'user_exp_a', 'name': 'Exp A', 'email': 'exp_a@test.com', 'role': 'ANALYST', 'password_hash': 'hash'})}"}
        headers_b = {"Authorization": f"Bearer {create_access_token({'id': 'user_exp_b', 'name': 'Exp B', 'email': 'exp_b@test.com', 'role': 'ANALYST', 'password_hash': 'hash'})}"}

        lean_project = {
            "metadata": {"company_name": "DYWIDAG LIMITADA", "cnpj": "43.073.873/0001-37", "period": "01/11/2026 - 30/11/2026"},
            "accounts": [
                {"code": "10001", "classification": "1.1.1.01.000001", "description": "CAIXA GERAL", "final_balance": 100.0, "indicator": "D", "is_analytical": True, "group": 1}
            ],
            "fichas": [
                {
                    "code": "10001",
                    "classification": "1.1.1.01.000001",
                    "description": "CAIXA GERAL",
                    "balance_sheet_balance": 100.0,
                    "indicator": "D",
                    "items": [{"id": "i1", "date": "30/11/2026", "description": "SALDO", "debit": 100.0, "credit": 0.0}],
                    "documents": [
                        {"id": "doc_1", "name": "comprovante_1.pdf", "size": 24, "has_binary": True},
                        {"id": "doc_2", "name": "planilha_2.txt", "size": 19, "has_binary": True},
                    ],
                }
            ],
        }

        pdf_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n"
        txt_bytes = b"Comprovante suporte"

        try:
            # --- 1. Excel export via staged session ---
            r_init = client.post("/api/balance-sheet/export-session/init", json=lean_project, headers=headers_a)
            self.assertEqual(r_init.status_code, 200, r_init.text)
            sid = r_init.json()["session_id"]

            # User B cannot upload to or finalize User A's session
            r_forbid = client.post(
                f"/api/balance-sheet/export-session/{sid}/documents",
                data={"doc_keys": ["10001::doc_1"]},
                files=[("files", ("comprovante_1.pdf", pdf_bytes, "application/pdf"))],
                headers=headers_b,
            )
            self.assertEqual(r_forbid.status_code, 403)

            # Upload in two separate batches
            r_up1 = client.post(
                f"/api/balance-sheet/export-session/{sid}/documents",
                data={"doc_keys": ["10001::doc_1"]},
                files=[("files", ("comprovante_1.pdf", pdf_bytes, "application/pdf"))],
                headers=headers_a,
            )
            self.assertEqual(r_up1.status_code, 200, r_up1.text)
            self.assertEqual(r_up1.json()["uploaded"], 1)

            r_up2 = client.post(
                f"/api/balance-sheet/export-session/{sid}/documents",
                data={"doc_keys": ["10001::doc_2"]},
                files=[("files", ("planilha_2.txt", txt_bytes, "text/plain"))],
                headers=headers_a,
            )
            self.assertEqual(r_up2.status_code, 200, r_up2.text)

            r_fin = client.post(f"/api/balance-sheet/export-session/{sid}/finalize?format=excel", headers=headers_a)
            self.assertEqual(r_fin.status_code, 200, r_fin.text)
            with zipfile.ZipFile(io.BytesIO(r_fin.content)) as zf:
                names = zf.namelist()
                ole_bins = [n for n in names if n.startswith("xl/embeddings/oleObject") and n.endswith(".bin")]
                self.assertEqual(len(ole_bins), 2)

            # --- 2. ZIP export via staged session ---
            r_init2 = client.post("/api/balance-sheet/export-session/init", json=lean_project, headers=headers_a)
            self.assertEqual(r_init2.status_code, 200, r_init2.text)
            sid2 = r_init2.json()["session_id"]

            r_up_all = client.post(
                f"/api/balance-sheet/export-session/{sid2}/documents",
                data={"doc_keys": ["10001::doc_1", "10001::doc_2"]},
                files=[
                    ("files", ("comprovante_1.pdf", pdf_bytes, "application/pdf")),
                    ("files", ("planilha_2.txt", txt_bytes, "text/plain")),
                ],
                headers=headers_a,
            )
            self.assertEqual(r_up_all.status_code, 200, r_up_all.text)

            r_zip = client.post(f"/api/balance-sheet/export-session/{sid2}/finalize?format=zip", headers=headers_a)
            self.assertEqual(r_zip.status_code, 200, r_zip.text)
            with zipfile.ZipFile(io.BytesIO(r_zip.content)) as zf:
                names = zf.namelist()
                self.assertTrue(any(n.endswith(".xlsx") for n in names))
                self.assertTrue(any(n.endswith("comprovante_1.pdf") for n in names))
                self.assertTrue(any(n.endswith("planilha_2.txt") for n in names))
        finally:
            conn = get_connection()
            try:
                with conn:
                    conn.execute("DELETE FROM users WHERE id IN ('user_exp_a', 'user_exp_b')")
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
