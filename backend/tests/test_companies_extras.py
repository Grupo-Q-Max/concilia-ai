import io
import unittest

import openpyxl
from fastapi.testclient import TestClient

from app.auth import create_access_token
from app.database import get_connection
from app.main import app


class TestCompaniesExtrasAndDePara(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        conn = get_connection()
        try:
            row = conn.execute("SELECT id, name, email, role FROM users LIMIT 1").fetchone()
            self.user = dict(row)
        finally:
            conn.close()
        self.headers = {"Authorization": f"Bearer {create_access_token(self.user)}"}

    def test_saved_company_run_lifecycle_and_mapping_rules(self):
        # 1. Save a CONDOMINIO run
        save_res = self.client.post(
            "/api/bank/companies/runs",
            json={
                "company_key": "CONDOMINIO",
                "title": "Consolidado Set/2026 (Atlanta)",
                "summary_text": "2 encontrados",
                "payload": {"test_ok": True},
            },
            headers=self.headers,
        )
        self.assertEqual(save_res.status_code, 200, save_res.text)
        run_id = save_res.json()["id"]
        self.assertGreaterEqual(save_res.json()["hours_remaining"], 70.0)

        # 2. List & get
        list_res = self.client.get("/api/bank/companies/runs?company_key=CONDOMINIO", headers=self.headers)
        self.assertEqual(list_res.status_code, 200)
        self.assertTrue(any(r["id"] == run_id for r in list_res.json()))

        get_res = self.client.get(f"/api/bank/companies/runs/{run_id}", headers=self.headers)
        self.assertEqual(get_res.status_code, 200)
        self.assertEqual(get_res.json()["payload"], {"test_ok": True})

        # 3. Extend +3 days
        ext_res = self.client.post(f"/api/bank/companies/runs/{run_id}/extend", json={"days": 3}, headers=self.headers)
        self.assertEqual(ext_res.status_code, 200)
        self.assertEqual(ext_res.json()["extensions_count"], 1)
        self.assertGreaterEqual(ext_res.json()["days_remaining"], 5)

        # 4. Delete
        del_res = self.client.delete(f"/api/bank/companies/runs/{run_id}", headers=self.headers)
        self.assertEqual(del_res.status_code, 200)

        # 5. Mapping rules CRUD
        r_create = self.client.post(
            "/api/bank/companies/mapping-rules",
            json={
                "company_key": "CONDOMINIO",
                "keyword": "Rend Pago Aplic Aut Mais",
                "debit_account": "1.1.1.02",
                "credit_account": "3.1.1.01",
            },
            headers=self.headers,
        )
        self.assertEqual(r_create.status_code, 200)
        rule_id = r_create.json()["id"]

        r_list = self.client.get("/api/bank/companies/mapping-rules?company_key=CONDOMINIO", headers=self.headers)
        self.assertTrue(any(r["id"] == rule_id for r in r_list.json()))

        # 6. Export Condominio Excel with mapping_rules + user_identification
        exp = self.client.post(
            "/api/bank/companies/condominio/export-excel",
            json={
                "consolidated_filename": "Rel.xls",
                "consolidated_total_rows": 10,
                "summary": {
                    "total_condominios": 1,
                    "total_extrato_rows": 2,
                    "total_encontrados": 0,
                    "total_rendimentos": 1,
                    "total_nao_encontrados": 1,
                    "valor_encontrados": 0.0,
                    "valor_nao_encontrados": 100.0,
                    "pct_encontrados": 50.0,
                },
                "mapping_rules": [r_create.json()],
                "condominios": [
                    {
                        "name": "Atlanta",
                        "filename": "atl.pdf",
                        "summary": {
                            "total_extrato": 2,
                            "encontrados_count": 0,
                            "rendimentos_count": 1,
                            "nao_encontrados_count": 1,
                            "valor_total_extrato": 100.73,
                            "valor_encontrados": 0.0,
                            "valor_nao_encontrados": 100.0,
                            "pct_encontrados": 50.0,
                        },
                        "encontrados": [],
                        "propostas": [],
                        "rendimentos": [
                            {
                                "date": "2026-09-11",
                                "date_br": "11/09/2026",
                                "extrato_history": "Rend Pago Aplic Aut Mais",
                                "amount": 0.73,
                                "status": "RENDIMENTO (EXTRATO)",
                            }
                        ],
                        "nao_encontrados": [
                            {
                                "date": "2026-09-25",
                                "date_br": "25/09/2026",
                                "extrato_history": "Sispag CONDOMINIO AMERI",
                                "amount": 100.0,
                                "reason": "Não encontrado",
                                "observation": "",
                                "user_identification": "Repasse Fundo Reserva",
                            }
                        ],
                    }
                ],
            },
            headers=self.headers,
        )
        self.assertEqual(exp.status_code, 200)
        wb = openpyxl.load_workbook(io.BytesIO(exp.content))
        ws = wb["Lançamento"]
        self.assertEqual(ws.cell(3, 7).value, "Conta Débito")
        self.assertEqual(ws.cell(3, 8).value, "Conta Crédito")
        # Row 4 (11/09 Rend Pago) should have 1.1.1.02 / 3.1.1.01
        self.assertEqual(ws.cell(4, 7).value, "1.1.1.02")
        self.assertEqual(ws.cell(4, 8).value, "3.1.1.01")
        # Row 5 (25/09 identified) should be IDENTIFICADO
        self.assertEqual(ws.cell(5, 5).value, "IDENTIFICADO")

        # Cleanup rule
        self.client.delete(f"/api/bank/companies/mapping-rules/{rule_id}", headers=self.headers)


if __name__ == "__main__":
    unittest.main()
