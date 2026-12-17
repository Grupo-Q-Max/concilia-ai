import unittest
import sys
import os
import tempfile
import pandas as pd
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from app.engine.opening_import import (
    read_opening, infer_headerless_mapping, detect_column_mapping, norm,
    inspect_opening_spreadsheet, validate_opening_spreadsheet
)
from app.engine.tab_export import format_composition_export_rows, make_workbook


class TestOpeningImport(unittest.TestCase):

    def test_reimports_exported_composition_with_signed_residuals(self):
        for account_type, sign in (("PAYABLE", -1), ("RECEIVABLE", 1)):
            with self.subTest(account_type=account_type), tempfile.TemporaryDirectory() as folder:
                titles = [
                    {"date": "2026-10-14", "history": "NF 101 ALFA", "nf": "101", "supplier": "ALFA",
                     "value": sign * 60, "original": 100, "matched_amount": 40, "remaining_amount": 60},
                    {"date": "2026-10-15", "history": "Baixa pendente NF 101 ALFA", "nf": "101", "supplier": "ALFA",
                     "value": -sign * 15, "remaining_amount": 15},
                    {"history": "Saldo anterior sem detalhamento", "kind": "Saldo anterior", "value": sign * 20},
                ]
                path = Path(folder) / "composicao.xlsx"
                with make_workbook({
                    "Resumo": [{"total": sign * 65}],
                    "Composicao": format_composition_export_rows(titles),
                    "Detalhamento das Baixas": [{"date": "2026-10-15", "history": "Baixa", "value": 40}] * 5,
                }) as workbook:
                    path.write_bytes(workbook.getvalue())

                preview = inspect_opening_spreadsheet(path)
                self.assertEqual(preview["sheet_name"], "Composicao")
                self.assertEqual(preview["columns"][preview["mapping"]["signed_amount"]]["header"], "Saldo assinado")
                mapping = {
                    key: preview["mapping"][key] for key in ("date", "history", "nf", "supplier")
                }
                mapping["open_amount"] = preview["mapping"]["signed_amount"]
                validation = validate_opening_spreadsheet(path, preview["header_row"], mapping, str(sign * 65), account_type)
                self.assertEqual(validation["count"], 2)
                self.assertEqual(Decimal(validation["total_amount"]), sign * 45)
                self.assertEqual(validation["difference"], "20.00")
                self.assertEqual(
                    [Decimal(row["value"]) for row in validation["sample"]], [sign * 60, -sign * 15]
                )
                self.assertEqual(validation["sample"][0]["trans_date"], "2026-10-14")
                self.assertEqual(validation["sample"][0]["extracted_nf"], "101")
                self.assertEqual(validation["sample"][0]["opening_source"]["sheet"], "Composicao")
                self.assertEqual(read_opening(path, account_type=account_type), validation["sample"])

    def test_open_balance_and_settlement_follow_account_nature(self):
        for account_type, sign in (("PAYABLE", -1), ("RECEIVABLE", 1)):
            with self.subTest(account_type=account_type), tempfile.TemporaryDirectory() as folder:
                path = os.path.join(folder, "exercicios.xlsx")
                pd.DataFrame([
                    ["Data", "Histórico", "NF e Fornecedor", "Valor em aberto", "Pagamentos ou recebimentos"],
                    ["2026-10-01", "Emissão", "NF 25 - Teste Ltda", 100, 0],
                    ["2026-10-02", "Baixa", "25 Teste Ltda", 0, 40],
                    ["2026-10-03", "Outro título", "NF 25 - Outro Ltda", 30, 0],
                    ["2026-10-04", "Baixa avulsa", "NF 26 - Terceiro Ltda", 0, 25],
                ]).to_excel(path, index=False, header=False)
                mapping = inspect_opening_spreadsheet(path)["mapping"]
                self.assertEqual(mapping["nf_supplier"], 2)
                self.assertEqual(mapping["settlement"], 4)
                preview = validate_opening_spreadsheet(path, 1, mapping, str(sign * 65), account_type)
                self.assertEqual(preview["difference"], "0.00")
                self.assertEqual(preview["open_amount_total"], "130.00")
                self.assertEqual(preview["settlement_total"], "65.00")
                self.assertEqual([Decimal(row["value"]) for row in preview["sample"]], [sign * 60, sign * 30, -sign * 25])
                self.assertEqual(preview["sample"][0]["opening_source"]["row_numbers"], [2, 3])

    def test_inspect_and_validate_opening(self):
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as f:
            temp_path = f.name

        try:
            df = pd.DataFrame([
                ["2024-12-31", "entrada conforme NOTA FISCAL 1", 1.0],
                ["2024-12-31", "NOTA FISCAL 2", 2.0],
                ["2024-12-31", "NOTA FISCAL 5", 51200.0],
            ])
            df.to_excel(temp_path, index=False, header=False)

            preview = inspect_opening_spreadsheet(temp_path)
            self.assertEqual(preview["row_count"], 3)
            self.assertEqual(preview["column_count"], 3)
            self.assertEqual(len(preview["columns"]), 3)
            self.assertEqual(preview["mapping"]["date"], 0)
            self.assertEqual(preview["mapping"]["value"], 2)

            val = validate_opening_spreadsheet(
                temp_path,
                header_row=0,
                column_mapping=preview["mapping"],
                job_initial_balance="51203.00"
            )
            self.assertTrue(val["valid"])
            self.assertEqual(val["count"], 3)
            self.assertEqual(val["total_amount"], "51203.00")
            self.assertEqual(val["difference"], "0.00")
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

    def test_explicit_column_mapping_read(self):
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as f:
            temp_path = f.name

        try:
            # File with col 0 = Amount, col 1 = Description, col 2 = Date
            df = pd.DataFrame([
                [500.0, "NF 999", "2024-12-31"],
                [150.0, "NF 888", "2024-12-31"],
            ])
            df.to_excel(temp_path, index=False, header=False)

            custom_map = {"value": 0, "history": 1, "date": 2}
            rows = read_opening(temp_path, column_mapping=custom_map, header_row=0)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["extracted_nf"], "999")
            self.assertEqual(rows[0]["value"], "-500.00")
            self.assertEqual(rows[1]["extracted_nf"], "888")
            self.assertEqual(rows[1]["value"], "-150.00")
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

    def test_headerless_3_columns_excel(self):
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as f:
            temp_path = f.name

        try:
            df = pd.DataFrame([
                ["2024-12-31", "entrada conforme NOTA FISCAL 1", 1.0],
                ["2024-12-31", "NOTA FISCAL 2", 2.0],
                ["2024-12-31", "NOTA FISCAL 3", 5.0],
                ["2024-12-31", "NOTA FISCAL 4", 10.0],
                ["2024-12-31", "NOTA FISCAL 5", 51200.0],
            ])
            df.to_excel(temp_path, index=False, header=False)

            rows = read_opening(temp_path)
            self.assertEqual(len(rows), 5)
            self.assertEqual(rows[0]["extracted_nf"], "1")
            self.assertEqual(rows[0]["value"], "-1.00")
            self.assertEqual(rows[0]["trans_date"], "2024-12-31")
            self.assertEqual(rows[4]["extracted_nf"], "5")
            self.assertEqual(rows[4]["value"], "-51200.00")
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

    def test_headerless_3_columns_csv(self):
        with tempfile.NamedTemporaryFile(suffix=".csv", delete=False, mode="w", encoding="utf-8") as f:
            f.write("2024-12-31,entrada conforme NOTA FISCAL 1,1\n")
            f.write("2024-12-31,NOTA FISCAL 2,2\n")
            f.write("2024-12-31,NOTA FISCAL 5,51200\n")
            temp_path = f.name

        try:
            rows = read_opening(temp_path)
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[0]["extracted_nf"], "1")
            self.assertEqual(rows[0]["value"], "-1.00")
            self.assertEqual(rows[2]["extracted_nf"], "5")
            self.assertEqual(rows[2]["value"], "-51200.00")
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

    def test_with_headers_3_columns(self):
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as f:
            temp_path = f.name

        try:
            df = pd.DataFrame([
                ["Data", "Histórico", "Valor"],
                ["2024-12-31", "NF 100 - FORNECEDOR ABC", 1500.50],
                ["2024-12-31", "NF 101 - FORNECEDOR XYZ", 3200.00],
            ])
            df.to_excel(temp_path, index=False, header=False)

            rows = read_opening(temp_path)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["extracted_nf"], "100")
            self.assertEqual(rows[0]["value"], "-1500.50")
            self.assertEqual(rows[1]["extracted_nf"], "101")
            self.assertEqual(rows[1]["value"], "-3200.00")
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)


if __name__ == '__main__':
    unittest.main()
