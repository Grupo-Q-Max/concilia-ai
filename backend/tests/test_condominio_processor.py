import io
import os
import tempfile
import unittest
from pathlib import Path

import openpyxl

from app.engine.condominio_processor import (
    export_condominio_to_excel,
    infer_condo_name_from_filename,
    process_condominio_reconciliation,
)


def _make_consolidated_xlsx(path: str) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Relatorio"
    # Standard Associacoes layout: Col A = Historico, Col B = Data, Col C = Debito (+), Col D = Credito (-)
    ws.append(["Documento", "Data", "Valor Débito", "Valor Crédito"])
    # Individual supplier payments (Col D -> PAGAMENTO negative)
    ws.append(["Eletricidade - NF:66074 - BTG PACTUAL - Bl. B", "09/09/2026", 0, 1974.48])
    ws.append(["Eletricidade - NF:93621 - ENEL - Bl. B", "11/09/2026", 0, 4665.41])
    ws.append(["Eletricidade - NF:66069 - BTG PACTUAL - Bl. A", "09/09/2026", 0, 1888.00])
    # Grouped Boleto 1063187 for Atlanta (Col C -> RECEBIMENTO positive, sums to 31133.88)
    ws.append(["Boleto: 1063187 / Taxa Condominio - Atlanta - Unid A-101", "04/09/2026", 20000.00, 0])
    ws.append(["Boleto: 1063187 / Taxa Condominio - Atlanta - Unid A-102", "04/09/2026", 11133.88, 0])
    # Grouped Boleto 1063188 for Philadelphia (sums to 29693.39 -> near-miss vs 26693.39)
    ws.append(["Boleto: 1063188 / Taxa Condominio - Philadelphia - Unid B-101", "04/09/2026", 19693.39, 0])
    ws.append(["Boleto: 1063188 / Taxa Condominio - Philadelphia - Unid B-102", "04/09/2026", 10000.00, 0])
    wb.save(path)


def _make_extrato_xlsx(path: str, rows) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Extrato"
    ws.append(["Data", "Lançamentos", "Valor (R$)"])
    for r in rows:
        ws.append(list(r))
    wb.save(path)


class TestCondominioProcessor(unittest.TestCase):
    def test_infer_condo_name_from_filename(self):
        self.assertEqual(
            infer_condo_name_from_filename("09_2026 extratos cc e invest. philadelphia 1.pdf"),
            "Philadelphia",
        )
        self.assertEqual(
            infer_condo_name_from_filename("09_2026 extratos cc e invest. atlanta.pdf"),
            "Atlanta",
        )

    def test_reconcile_exact_grouped_missing_and_excel_export(self):
        with tempfile.TemporaryDirectory() as td:
            cons_path = os.path.join(td, "Relatorio_consolidado.xlsx")
            phil_path = os.path.join(td, "09_2026 extratos philadelphia.xlsx")
            atl_path = os.path.join(td, "09_2026 extratos atlanta.xlsx")
            out_xlsx = os.path.join(td, "out.xlsx")

            _make_consolidated_xlsx(cons_path)
            _make_extrato_xlsx(
                phil_path,
                [
                    ("09/09/2026", "BOLETO PAGO BTG PACTUAL", -1974.48),
                    ("11/09/2026", "BOLETO PAGO ENEL DISTRIB", -4665.41),
                    ("09/09/2026", "Sispag CONDOMINIO AMERI", 26693.39),
                    ("11/09/2026", "Rend Pago Aplic Aut Mais", 0.72),
                ],
            )
            _make_extrato_xlsx(
                atl_path,
                [
                    ("09/09/2026", "BOLETO PAGO BTG PACTUAL", -1888.00),
                    ("09/09/2026", "Sispag CONDOMINIO AMERI", 31133.88),
                    ("25/09/2026", "Sispag TRANSF CC MESMA", -15185.13),
                ],
            )

            res = process_condominio_reconciliation(
                cons_path,
                "Relatorio_consolidado.xlsx",
                [
                    (phil_path, "09_2026 extratos philadelphia.xlsx", None),
                    (atl_path, "09_2026 extratos atlanta.xlsx", None),
                ],
            )

            self.assertEqual(res["summary"]["total_condominios"], 2)
            self.assertEqual(res["summary"]["total_extrato_rows"], 7)
            self.assertEqual(res["summary"]["total_encontrados"], 4)
            self.assertEqual(res["summary"]["total_nao_encontrados"], 3)

            phil = res["condominios"][0]
            self.assertEqual(phil["name"], "Philadelphia")
            self.assertEqual(phil["summary"]["encontrados_count"], 2)
            self.assertEqual(phil["summary"]["nao_encontrados_count"], 2)
            # 26693.39 should have the near-Boleto 1063188 hint; 0.72 should NOT
            miss_by_amt = {m["amount"]: m for m in phil["nao_encontrados"]}
            self.assertIn("1063188", miss_by_amt[26693.39]["observation"])
            self.assertEqual(miss_by_amt[0.72]["observation"], "")

            atl = res["condominios"][1]
            self.assertEqual(atl["name"], "Atlanta")
            self.assertEqual(atl["summary"]["encontrados_count"], 2)
            self.assertEqual(atl["summary"]["nao_encontrados_count"], 1)
            # Verify grouped Boleto 1063187 match
            grouped = [e for e in atl["encontrados"] if "1063187" in e["match_type"]]
            self.assertEqual(len(grouped), 1)
            self.assertEqual(grouped[0]["consolidated_items_count"], 2)

            # Export Excel and verify tabs
            export_condominio_to_excel(res, out_xlsx)
            wb = openpyxl.load_workbook(out_xlsx)
            self.assertEqual(
                wb.sheetnames,
                ["Resumo", "Philadelphia", "Atlanta", "Não Encontrados (Todos)"],
            )

    def test_api_condominio_endpoints(self):
        from fastapi.testclient import TestClient
        from app.main import app

        client = TestClient(app)
        with tempfile.TemporaryDirectory() as td:
            cons_path = os.path.join(td, "Relatorio_consolidado.xlsx")
            atl_path = os.path.join(td, "extrato_atlanta.xlsx")
            _make_consolidated_xlsx(cons_path)
            _make_extrato_xlsx(
                atl_path,
                [
                    ("09/09/2026", "BOLETO PAGO BTG PACTUAL", -1888.00),
                    ("09/09/2026", "Sispag CONDOMINIO AMERI", 31133.88),
                ],
            )
            with open(cons_path, "rb") as fc, open(atl_path, "rb") as fa:
                resp = client.post(
                    "/api/bank/companies/condominio/process",
                    files=[
                        ("consolidated_file", ("Relatorio_consolidado.xlsx", fc.read(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
                        ("extrato_files", ("extrato_atlanta.xlsx", fa.read(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
                    ],
                    data={"condo_names": '["Atlanta Custom"]'},
                )
            self.assertEqual(resp.status_code, 200, resp.text)
            payload = resp.json()
            self.assertEqual(payload["condominios"][0]["name"], "Atlanta Custom")
            self.assertEqual(payload["summary"]["total_encontrados"], 2)

            exp_resp = client.post("/api/bank/companies/condominio/export-excel", json=payload)
            self.assertEqual(exp_resp.status_code, 200)
            wb = openpyxl.load_workbook(io.BytesIO(exp_resp.content))
            self.assertIn("Atlanta Custom", wb.sheetnames)
            self.assertIn("Resumo", wb.sheetnames)


if __name__ == "__main__":
    unittest.main()
