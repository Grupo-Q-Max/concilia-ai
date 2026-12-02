import io
import os
import tempfile
import unittest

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
    # Grouped Boleto 1063187 for Atlanta on DIFFERENT date (04/09 vs 09/09) -> proposed for approval
    ws.append(["Boleto: 1063187 / Taxa Condominio - Atlanta - Unid A-101", "04/09/2026", 20000.00, 0])
    ws.append(["Boleto: 1063187 / Taxa Condominio - Atlanta - Unid A-102", "04/09/2026", 11133.88, 0])
    # Grouped Boleto 1063188 for Philadelphia (sums to 29693.39 -> near-miss vs 26693.39)
    ws.append(["Boleto: 1063188 / Taxa Condominio - Philadelphia - Unid B-101", "04/09/2026", 19693.39, 0])
    ws.append(["Boleto: 1063188 / Taxa Condominio - Philadelphia - Unid B-102", "04/09/2026", 10000.00, 0])
    # Two separate items on DIFFERENT distant dates (02/09 and 28/09) that combine to -500.00
    ws.append(["Manutencao Elevador Parte 1 - Atlanta", "02/09/2026", 0, 300.00])
    ws.append(["Manutencao Elevador Parte 2 - Atlanta", "28/09/2026", 0, 200.00])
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

    def test_reconcile_proposals_rendimentos_and_lancamento_sheet(self):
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
                    ("09/09/2026", "Apl Aplic Aut Mais", -24718.91),
                    ("11/09/2026", "Res Aplic Aut Mais", 4664.69),
                    ("15/09/2026", "Tar/Custas Cobrança", -12.50),
                ],
            )
            _make_extrato_xlsx(
                atl_path,
                [
                    ("09/09/2026", "BOLETO PAGO BTG PACTUAL", -1888.00),
                    ("09/09/2026", "Sispag CONDOMINIO AMERI", 31133.88),
                    ("10/09/2026", "BOLETO PAGO ELEVADOR", -500.00),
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
            self.assertEqual(res["summary"]["total_extrato_rows"], 11)
            self.assertEqual(res["summary"]["total_encontrados"], 3)
            self.assertEqual(res["summary"]["total_propostas"], 2)  # Boleto 1063187 + cross-date 2-item -500.00 combo
            self.assertEqual(res["summary"]["total_rendimentos"], 4)  # Rend Pago + Apl + Res + Tar/Custas
            self.assertEqual(res["summary"]["total_nao_encontrados"], 2)

            phil = res["condominios"][0]
            self.assertEqual(phil["name"], "Philadelphia")
            self.assertEqual(len(phil["rendimentos"]), 4)
            rend_hists = {r["extrato_history"] for r in phil["rendimentos"]}
            self.assertEqual(
                rend_hists,
                {
                    "Rend Pago Aplic Aut Mais",
                    "Apl Aplic Aut Mais",
                    "Res Aplic Aut Mais",
                    "PAGAMENTO Tar/Custas Cobrança",
                },
            )
            self.assertEqual(len(phil["nao_encontrados"]), 1)
            self.assertIn("1063188", phil["nao_encontrados"][0]["observation"])

            atl = res["condominios"][1]
            self.assertEqual(atl["name"], "Atlanta")
            self.assertEqual(len(atl["propostas"]), 2)
            self.assertTrue(any("1063187" in p["match_type"] for p in atl["propostas"]))
            self.assertTrue(any("Combinação de 2" in p["match_type"] for p in atl["propostas"]))

            # Export Excel and verify Resumo + Lançamento + per-condo tabs
            export_condominio_to_excel(res, out_xlsx)
            wb = openpyxl.load_workbook(out_xlsx)
            self.assertEqual(
                wb.sheetnames,
                ["Resumo", "Lançamento", "Philadelphia", "Atlanta", "Não Encontrados (Todos)"],
            )
            ws_lanc = wb["Lançamento"]
            lanc_hists = [ws_lanc.cell(r, 3).value for r in range(4, ws_lanc.max_row + 1)]
            self.assertIn("Rend Pago Aplic Aut Mais", lanc_hists)
            self.assertIn("Apl Aplic Aut Mais", lanc_hists)
            self.assertIn("Res Aplic Aut Mais", lanc_hists)
            self.assertIn("PAGAMENTO Tar/Custas Cobrança", lanc_hists)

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
            self.assertEqual(payload["summary"]["total_encontrados"], 1)
            self.assertEqual(payload["summary"]["total_propostas"], 1)

            exp_resp = client.post("/api/bank/companies/condominio/export-excel", json=payload)
            self.assertEqual(exp_resp.status_code, 200)
            wb = openpyxl.load_workbook(io.BytesIO(exp_resp.content))
            self.assertIn("Lançamento", wb.sheetnames)
            self.assertIn("Atlanta Custom", wb.sheetnames)


if __name__ == "__main__":
    unittest.main()
