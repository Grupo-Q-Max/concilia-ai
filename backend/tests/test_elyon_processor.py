import datetime as dt
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

import openpyxl

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.engine.elyon_processor import (
    export_elyon_to_excel,
    process_elyon_separate_files,
    process_elyon_workbook,
)


def _make_elyon_workbook(path: str):
    wb = openpyxl.Workbook()

    # Extrato sheet (Col A = Data, Col E = Valor)
    ws_ext = wb.active
    ws_ext.title = "Extrato"
    ws_ext.append(["Data", "Histórico", "Doc", "Tipo", "Valor"])
    ws_ext.append([dt.date(2026, 10, 1), "TED ENVIADA", "1", "D", -30000.00])
    ws_ext.append([dt.date(2026, 10, 8), "CREDITO CLIENTE", "2", "C", 4086.80])
    ws_ext.append([dt.date(2026, 10, 13), "PGTO DIVERSO", "3", "D", -5000.00])  # Divergent day

    # Recebidos sheet (Col F = Data, G = Título, H = Proprietário, J = Corrigido, M = Conta)
    ws_rec = wb.create_sheet("Recebidos")
    ws_rec.append([None, "Emissão", "Competência", "Vencimento", "Pagamento", "Data Conciliação", "Título", "Proprietário", "Valor", "Corrigido", "Juros", "Desconto", "Conta", "Banco"])
    ws_rec.append([None, dt.date(2026, 9, 25), dt.date(2026, 9, 25), None, dt.date(2026, 10, 8), dt.date(2026, 10, 8), "NFEEL212209-1/1", "SOMOS SISTEMAS", 2334.30, 2031.31, None, None, "   Duplicatas à Receber", "14- Santander"])
    ws_rec.append([None, dt.date(2026, 9, 24), dt.date(2026, 9, 24), None, dt.date(2026, 10, 8), dt.date(2026, 10, 8), "NFEEL211969-1/1", "SOMOS SISTEMAS", 2359.10, 2055.49, None, None, "   Duplicatas à Receber", "14- Santander"])

    # Pagos sheet (Col F = Data, G = Título, H = Proprietário, J = Corrigido -> negated, M = Conta)
    ws_pag = wb.create_sheet("Pagos")
    ws_pag.append([None, "Emissão", "Competência", "Vencimento", "Pagamento", "Data Conciliação", "Título", "Proprietário", "Valor", "Corrigido", "Acréscimo", "Desconto", "Conta", "Banco"])
    ws_pag.append([None, dt.date(2026, 10, 1), dt.date(2026, 10, 1), dt.date(2026, 10, 1), dt.date(2026, 10, 1), dt.date(2026, 10, 1), "NF - 65", "ALLSERV CONSULTORIA", 30000.00, 30000.00, None, None, "BPO ADM", "14- Santander"])
    ws_pag.append([None, dt.date(2026, 10, 10), dt.date(2026, 10, 10), dt.date(2026, 10, 10), dt.date(2026, 10, 13), dt.date(2026, 10, 13), "Registro de Marca", "RESOLVA ASSESSORIA", 8206.34, 8206.34, None, None, "Auditoria e Consultoria", "14- Santander"])

    wb.save(path)


class TestElyonProcessor(unittest.TestCase):
    def test_process_unified_workbook_and_export_excel(self):
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as f_in:
            in_path = f_in.name
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as f_out:
            out_path = f_out.name

        try:
            _make_elyon_workbook(in_path)
            res = process_elyon_workbook(in_path)

            self.assertEqual(res["company"], "ELYON")
            self.assertEqual(res["summary"]["count_pagos"], 2)
            self.assertEqual(res["summary"]["count_recebidos"], 2)
            self.assertEqual(res["summary"]["count_relatorio"], 4)
            self.assertAlmostEqual(res["summary"]["total_pagos"], -38206.34, places=2)
            self.assertAlmostEqual(res["summary"]["total_recebidos"], 4086.80, places=2)
            self.assertAlmostEqual(res["summary"]["total_extrato"], -30913.20, places=2)
            self.assertEqual(res["summary"]["days_total"], 3)
            self.assertEqual(res["summary"]["days_ok"], 2)
            self.assertEqual(res["summary"]["days_divergent"], 1)

            # Verify standardized histories
            histories = [r["history"] for r in res["relatorio"]]
            self.assertIn("PGTO ALLSERV CONSULTORIA BPO ADM NF - 65", histories)
            self.assertIn("RECEBIMENTO SOMOS SISTEMAS Duplicatas à Receber NFEEL212209-1/1", histories)

            # Verify daily Conferencia math (Valor Extrato - Valor Relatório)
            by_date = {c["date"]: c for c in res["conferencia"]}
            self.assertEqual(by_date["2026-10-01"]["status"], "OK")
            self.assertAlmostEqual(by_date["2026-10-01"]["diferenca"], 0.0, places=2)
            self.assertEqual(by_date["2026-10-08"]["status"], "OK")
            self.assertAlmostEqual(by_date["2026-10-08"]["diferenca"], 0.0, places=2)
            self.assertEqual(by_date["2026-10-13"]["status"], "DIVERGENTE")
            self.assertAlmostEqual(by_date["2026-10-13"]["diferenca"], 3206.34, places=2)

            # Export to Excel and validate sheets + live formulas
            export_elyon_to_excel(res, out_path)
            wb = openpyxl.load_workbook(out_path, data_only=False)
            self.assertEqual(wb.sheetnames[:2], ["Conferencia", "Relatório"])
            self.assertIn("Itens Divergentes", wb.sheetnames)
            ws_conf = wb["Conferencia"]
            self.assertEqual(ws_conf["A1"].value, "Data")
            self.assertEqual(ws_conf["D2"].value, "=ROUND(B2-C2,2)")
            self.assertEqual(ws_conf["A5"].value, "TOTAL")
            self.assertEqual(ws_conf["B5"].value, "=SUM(B2:B4)")
            ws_rel = wb["Relatório"]
            self.assertEqual([ws_rel["A1"].value, ws_rel["B1"].value, ws_rel["C1"].value], ["Data", "Título", "Valor"])
            self.assertEqual(ws_rel.max_row, 5)
        finally:
            for p in (in_path, out_path):
                if os.path.exists(p):
                    os.remove(p)

    def test_process_three_separate_files_and_api_endpoints(self):
        from fastapi.testclient import TestClient
        from app.main import app
        from tests.support import auth_headers, create_test_user

        wb_pag = openpyxl.Workbook()
        ws_p = wb_pag.active
        ws_p.append(["", "", "", "", "", "Data Conciliação", "Título", "Proprietário", "Valor", "Corrigido", "", "", "Conta"])
        ws_p.append(["", "", "", "", "", "15/10/2026", "NFS 151", "FORNECEDOR PJ", 500.0, 500.0, "", "", "Contrato Fixo"])

        wb_rec = openpyxl.Workbook()
        ws_r = wb_rec.active
        ws_r.append(["", "", "", "", "", "Data Conciliação", "Título", "Proprietário", "Valor", "Corrigido", "", "", "Conta"])
        ws_r.append(["", "", "", "", "", "15/10/2026", "NF 900", "CLIENTE ABC", 1200.0, 1200.0, "", "", "Duplicatas"])

        ext_csv = "Data;Hist;Doc;Tipo;Valor\n15/10/2026;RESUMO DIA;1;C;700,00\n"

        pag_buf = io.BytesIO()
        wb_pag.save(pag_buf)
        rec_buf = io.BytesIO()
        wb_rec.save(rec_buf)

        client = TestClient(app, headers=auth_headers(create_test_user()))
        resp = client.post(
            "/api/bank/companies/elyon/process",
            files={
                "pagos_file": ("pagos.xlsx", pag_buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
                "recebidos_file": ("recebidos.xlsx", rec_buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
                "extrato_file": ("extrato.csv", ext_csv.encode("utf-8"), "text/csv"),
            },
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertEqual(data["summary"]["days_ok"], 1)
        self.assertEqual(data["summary"]["days_divergent"], 0)
        self.assertAlmostEqual(data["summary"]["total_relatorio"], 700.0, places=2)
        self.assertAlmostEqual(data["summary"]["total_extrato"], 700.0, places=2)

        # Also test Excel export endpoint
        exp_resp = client.post("/api/bank/companies/elyon/export-excel", json=data)
        self.assertEqual(exp_resp.status_code, 200, exp_resp.text)
        self.assertTrue(exp_resp.content.startswith(b"PK"))

    def test_multi_bank_detection_and_filtering(self):
        """Verifies ELYON detects multiple banks in Col N, asks user to choose, and filters strictly by chosen bank."""
        from fastapi.testclient import TestClient
        from app.main import app
        from tests.support import auth_headers, create_test_user

        wb = openpyxl.Workbook()
        ws_ext = wb.active
        ws_ext.title = "Extrato"
        ws_ext.append(["Data", "Hist", "Doc", "Tipo", "Valor"])
        ws_ext.append([dt.date(2026, 10, 10), "PIX ITAU", "1", "C", 1000.00])

        ws_rec = wb.create_sheet("Recebidos")
        ws_rec.append([None, "Emissão", "Competência", "Venc", "Pagto", "Data Conciliação", "Título", "Proprietário", "Valor", "Corrigido", "Juros", "Desc", "Conta", "Banco"])
        ws_rec.append([None, dt.date(2026, 10, 1), dt.date(2026, 10, 1), None, dt.date(2026, 10, 10), dt.date(2026, 10, 10), "NF 1", "CLIENTE A", 1000.0, 1000.0, None, None, "Duplicatas", "03 - Itaú - Elyon"])
        ws_rec.append([None, dt.date(2026, 10, 1), dt.date(2026, 10, 1), None, dt.date(2026, 10, 10), dt.date(2026, 10, 10), "NF 2", "CLIENTE B", 500.0, 500.0, None, None, "Duplicatas", "02 - Banco do Brasil - Elyon"])

        ws_pag = wb.create_sheet("Pagos")
        ws_pag.append([None, "Emissão", "Competência", "Venc", "Pagto", "Data Conciliação", "Título", "Proprietário", "Valor", "Corrigido", "Acr", "Desc", "Conta", "Banco"])
        ws_pag.append([None, dt.date(2026, 10, 5), dt.date(2026, 10, 5), None, dt.date(2026, 10, 10), dt.date(2026, 10, 10), "DARF", "RECEITA FEDERAL", 250.0, 250.0, None, None, "Impostos", "28 - Santander Allserv"])

        buf = io.BytesIO()
        wb.save(buf)
        raw_xlsx = buf.getvalue()

        client = TestClient(app, headers=auth_headers(create_test_user()))

        # 1. First call without bank_filter -> detects 3 banks and sets needs_bank_selection = True
        r1 = client.post(
            "/api/bank/companies/elyon/process",
            files={"workbook_file": ("multi_banco.xlsx", raw_xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        self.assertEqual(r1.status_code, 200, r1.text)
        d1 = r1.json()
        self.assertTrue(d1["needs_bank_selection"])
        self.assertIsNone(d1["selected_bank"])
        bank_names = [b["name"] for b in d1["available_banks"]]
        self.assertEqual(bank_names, ["02 - Banco do Brasil - Elyon", "03 - Itaú - Elyon", "28 - Santander Allserv"])

        # 2. Second call choosing "03 - Itaú - Elyon" -> strictly matches Extrato (R$ 1.000,00 -> Diferença 0,00!)
        r2 = client.post(
            "/api/bank/companies/elyon/process",
            files={"workbook_file": ("multi_banco.xlsx", raw_xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            data={"bank_filter": "03 - Itaú - Elyon"},
        )
        self.assertEqual(r2.status_code, 200, r2.text)
        d2 = r2.json()
        self.assertFalse(d2["needs_bank_selection"])
        self.assertEqual(d2["selected_bank"], "03 - Itaú - Elyon")
        self.assertEqual(d2["summary"]["count_relatorio"], 1)
        self.assertEqual(d2["summary"]["days_ok"], 1)
        self.assertEqual(d2["summary"]["days_divergent"], 0)
        self.assertAlmostEqual(d2["summary"]["total_diferenca"], 0.0, places=2)

    def test_associacoes_condominio_consolidate_transform_and_export(self):
        """Tests ASSOCIAÇÕES E CONDOMÍNIO multi-file consolidation, PAGAMENTO(-)/RECEBIMENTO(+) transformation, and Excel export."""
        from fastapi.testclient import TestClient
        from app.main import app
        from tests.support import auth_headers, create_test_user

        # File 1: Excel with 2 sheets (Col A=HISTÓRICO, B=DATA, C=DÉBITO, D=CRÉDITO)
        wb1 = openpyxl.Workbook()
        ws1 = wb1.active
        ws1.title = "Jan"
        ws1.append(["HISTÓRICO", "DATA", "DÉBITO", "CRÉDITO"])
        ws1.append(["TAXA CONDOMINIAL APTO 101", dt.date(2026, 1, 10), 850.00, 0.00])
        ws1.append(["CONTA DE ENERGIA ENEL", dt.date(2026, 1, 12), 0.00, 420.50])
        ws2 = wb1.create_sheet("Fev")
        ws2.append(["HISTÓRICO", "DATA", "DÉBITO", "CRÉDITO"])
        ws2.append(["TAXA CONDOMINIAL APTO 102", dt.date(2026, 2, 10), 850.00, None])

        buf1 = io.BytesIO()
        wb1.save(buf1)

        # File 2: CSV statement
        csv2 = "HISTÓRICO;DATA;DÉBITO;CRÉDITO\nMANUTENCAO ELEVADOR;15/02/2026;0,00;300,00\n"

        client = TestClient(app, headers=auth_headers(create_test_user()))
        resp = client.post(
            "/api/bank/companies/associacoes/process",
            files=[
                ("files", ("extrato_jan_fev.xlsx", buf1.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
                ("files", ("extrato_extra.csv", csv2.encode("utf-8"), "text/csv")),
            ],
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertEqual(data["summary"]["files_count"], 2)
        self.assertEqual(data["summary"]["count_total"], 4)
        self.assertEqual(data["summary"]["count_recebimentos"], 2)
        self.assertEqual(data["summary"]["count_pagamentos"], 2)
        self.assertAlmostEqual(data["summary"]["total_recebimentos"], 1700.00, places=2)
        self.assertAlmostEqual(data["summary"]["total_pagamentos"], -720.50, places=2)
        self.assertAlmostEqual(data["summary"]["total_liquido"], 979.50, places=2)

        tr = data["transformado"]
        self.assertEqual(tr[0]["history"], "RECEBIMENTO TAXA CONDOMINIAL APTO 101")
        self.assertAlmostEqual(tr[0]["amount"], 850.00, places=2)
        self.assertEqual(tr[1]["history"], "PAGAMENTO CONTA DE ENERGIA ENEL")
        self.assertAlmostEqual(tr[1]["amount"], -420.50, places=2)
        self.assertEqual(tr[3]["history"], "PAGAMENTO MANUTENCAO ELEVADOR")
        self.assertAlmostEqual(tr[3]["amount"], -300.00, places=2)

        # Export to Excel and check Transformado + Consolidado sheets
        exp = client.post("/api/bank/companies/associacoes/export-excel", json=data)
        self.assertEqual(exp.status_code, 200, exp.text)
        wb_out = openpyxl.load_workbook(io.BytesIO(exp.content), data_only=False)
        self.assertEqual(wb_out.sheetnames, ["Transformado", "Consolidado"])
        ws_tr = wb_out["Transformado"]
        self.assertEqual([ws_tr["A1"].value, ws_tr["B1"].value, ws_tr["C1"].value], ["DATA", "HISTÓRICO", "VALOR"])
        self.assertEqual(ws_tr["B2"].value, "RECEBIMENTO TAXA CONDOMINIAL APTO 101")
        self.assertEqual(ws_tr["C3"].value, -420.5)
        self.assertEqual(ws_tr["C6"].value, "=SUM(C2:C5)")


if __name__ == "__main__":
    unittest.main()
