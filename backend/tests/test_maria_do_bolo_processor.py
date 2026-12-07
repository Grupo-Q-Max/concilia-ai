import io
import os
import tempfile
import unittest
from unittest.mock import patch

import openpyxl

from app.engine.maria_do_bolo_processor import (
    export_maria_do_bolo_to_excel,
    process_maria_do_bolo,
)


def _make_extrato_xlsx(path: str, rows) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Extrato"
    ws.append(["Data", "Lançamentos", "Valor (R$)"])
    for r in rows:
        ws.append(list(r))
    wb.save(path)


class TestMariaDoBoloProcessor(unittest.TestCase):
    def test_process_conferencia_and_export_excel(self):
        fake_parsed = {
            "conta": "0996412 - C/C ITAU 99641-2",
            "periodo": "01-10-2026 a 31-10-2026",
            "loja": "4-DONA MARIA DO BOLO COMERCIO LT",
            "saldo_inicial": 21926.03,
            "saldo_final": 21846.83,
            "rows": [
                {
                    "date": "2026-10-01",
                    "date_br": "01/10/2026",
                    "history": "RECEBIMENTO PEDIDOS - PEDIDO",
                    "descricao": "PEDIDOS",
                    "observacao": "PEDIDO",
                    "origin": "RECEBIMENTO",
                    "amount": 52.30,
                    "saldo": 21978.33,
                },
                {
                    "date": "2026-10-01",
                    "date_br": "01/10/2026",
                    "history": "PAGAMENTO NESTLE",
                    "descricao": "NESTLE",
                    "observacao": "",
                    "origin": "PAGAMENTO",
                    "amount": -131.50,
                    "saldo": 21846.83,
                },
            ],
            "summary": {
                "total_rows": 2,
                "count_recebimentos": 1,
                "count_pagamentos": 1,
                "total_creditos": 52.30,
                "total_debitos": -131.50,
                "resultado_liquido": -79.20,
                "saldo_inicial": 21926.03,
                "saldo_final": 21846.83,
            },
        }

        with tempfile.TemporaryDirectory() as td:
            ext_path = os.path.join(td, "extrato.xlsx")
            out_xlsx = os.path.join(td, "out.xlsx")
            _make_extrato_xlsx(
                ext_path,
                [
                    ("01/10/2026", "PIX RECEBIDO", 52.30),
                    ("01/10/2026", "BOLETO NESTLE", -131.50),
                    ("02/10/2026", "TARIFA BANCARIA", -10.00),
                ],
            )

            with patch("app.engine.maria_do_bolo_processor.parse_maria_do_bolo_pdf", return_value=fake_parsed):
                res = process_maria_do_bolo("dummy.pdf", "maria.pdf", extrato_path=ext_path, extrato_filename="extrato.xlsx")

            self.assertTrue(res["has_extrato"])
            self.assertEqual(res["conferencia_summary"]["days_ok"], 1)
            self.assertEqual(res["conferencia_summary"]["days_divergent"], 1)

            export_maria_do_bolo_to_excel(res, out_xlsx)
            wb = openpyxl.load_workbook(out_xlsx)
            self.assertEqual(wb.sheetnames, ["Maria do Bolo", "Conferência", "Itens Divergentes"])
            ws = wb["Maria do Bolo"]
            self.assertEqual([ws.cell(2, i).value for i in range(1, 5)], ["DATA", "HISTÓRICO", "VALOR", "SALDO"])
            self.assertEqual(ws.cell(3, 2).value, "SALDO INICIAL")
            self.assertEqual(ws.cell(4, 2).value, "RECEBIMENTO PEDIDOS - PEDIDO")
            self.assertEqual(ws.cell(5, 2).value, "PAGAMENTO NESTLE")

    def test_api_export_endpoint(self):
        from fastapi.testclient import TestClient
        from app.main import app
        from tests.support import auth_headers, create_test_user

        client = TestClient(app, headers=auth_headers(create_test_user()))
        payload = {
            "conta": "C/C ITAU 99641-2",
            "periodo": "01-10-2026 a 31-10-2026",
            "loja": "MARIA DO BOLO",
            "saldo_inicial": 100.0,
            "saldo_final": 150.0,
            "rows": [
                {"date": "2026-10-01", "date_br": "01/10/2026", "history": "RECEBIMENTO PEDIDOS - PIX QR", "amount": 50.0, "saldo": 150.0}
            ],
            "summary": {"total_rows": 1, "count_recebimentos": 1, "count_pagamentos": 0, "resultado_liquido": 50.0, "saldo_final": 150.0},
            "conferencia": [],
            "extrato_items": [],
        }
        resp = client.post("/api/bank/companies/maria-do-bolo/export-excel", json=payload)
        self.assertEqual(resp.status_code, 200)
        wb = openpyxl.load_workbook(io.BytesIO(resp.content))
        self.assertIn("Maria do Bolo", wb.sheetnames)


if __name__ == "__main__":
    unittest.main()
