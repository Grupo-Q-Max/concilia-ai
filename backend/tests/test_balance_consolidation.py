import io
import os
import tempfile
import unittest

import openpyxl


def _build_balancete_xlsx(rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Balancete"
    ws.append(["BALANCETE DE VERIFICAÇÃO"])
    ws.append(["Código", "Classificação", "Descrição da Conta", "Saldo Anterior", "Débito", "Crédito", "Saldo Atual"])
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class TestBalanceConsolidation(unittest.TestCase):
    def test_consolidate_unifies_matching_code_and_description_and_lists_others(self):
        from app.engine.balance_consolidation import (
            consolidate_balance_files,
            export_balance_consolidation_to_excel,
        )

        emp_a = _build_balancete_xlsx([
            ["1", "1", "ATIVO", "1000,00D", "500,00", "200,00", "1300,00D"],
            ["10", "1.1.01", "Caixa Geral", "400,00D", "200,00", "100,00", "500,00D"],
            ["20", "1.1.02", "Banco Itaú", "600,00D", "300,00", "100,00", "800,00D"],
            ["30", "1.1.03", "Aplicação Exclusiva A", "0,00", "100,00", "0,00", "100,00D"],
            ["2", "2", "PASSIVO", "1000,00C", "0,00", "300,00", "1300,00C"],
            ["200", "2.1.01", "Fornecedores", "1000,00C", "0,00", "300,00", "1300,00C"],
        ])
        emp_b = _build_balancete_xlsx([
            ["1", "1", "ATIVO", "2000,00D", "1000,00", "500,00", "2500,00D"],
            ["10", "1.1.01", "CAIXA GERAL", "500,00D", "300,00", "100,00", "700,00D"],
            ["20", "1.1.02", "Banco Santander", "1500,00D", "700,00", "400,00", "1800,00D"],
            ["40", "1.1.04", "Clientes Exclusivo B", "0,00", "250,00", "0,00", "250,00D"],
            ["2", "2", "PASSIVO", "2000,00C", "0,00", "500,00", "2500,00C"],
            ["200", "2.1.01", "Fornecedores", "2000,00C", "0,00", "500,00", "2500,00C"],
        ])

        with tempfile.TemporaryDirectory() as tmp:
            pa = os.path.join(tmp, "Empresa_Alpha.xlsx")
            pb = os.path.join(tmp, "Empresa_Beta.xlsx")
            with open(pa, "wb") as f:
                f.write(emp_a)
            with open(pb, "wb") as f:
                f.write(emp_b)

            res = consolidate_balance_files([(pa, "Empresa_Alpha.xlsx"), (pb, "Empresa_Beta.xlsx")])
            self.assertEqual(res["summary"]["companies_count"], 2)

            by_key = {(r["code"], r["description"].upper()): r for r in res["rows"]}
            # Same code (10) + same description (Caixa Geral / CAIXA GERAL) -> unified & summed!
            caixa = by_key[("10", "CAIXA GERAL")]
            self.assertEqual(caixa["status"], "UNIFICADA")
            self.assertEqual(caixa["companies_count"], 2)
            self.assertAlmostEqual(caixa["initial"], 900.0, places=2)
            self.assertAlmostEqual(caixa["debit"], 500.0, places=2)
            self.assertAlmostEqual(caixa["credit"], 200.0, places=2)
            self.assertAlmostEqual(caixa["balance"], 1200.0, places=2)
            self.assertAlmostEqual(caixa["by_company"]["Empresa Alpha"], 500.0, places=2)
            self.assertAlmostEqual(caixa["by_company"]["Empresa Beta"], 700.0, places=2)

            # Same code (20) but DIFFERENT description (Banco Itaú vs Banco Santander) -> kept separate!
            self.assertIn(("20", "BANCO ITAÚ"), by_key)
            self.assertIn(("20", "BANCO SANTANDER"), by_key)
            self.assertEqual(by_key[("20", "BANCO ITAÚ")]["status"], "EXCLUSIVA")
            self.assertEqual(by_key[("20", "BANCO SANTANDER")]["status"], "EXCLUSIVA")

            # Exclusive accounts listed
            self.assertIn(("30", "APLICAÇÃO EXCLUSIVA A"), by_key)
            self.assertIn(("40", "CLIENTES EXCLUSIVO B"), by_key)

            # Fornecedores (code 200, credit nature) unified
            forn = by_key[("200", "FORNECEDORES")]
            self.assertEqual(forn["status"], "UNIFICADA")
            self.assertAlmostEqual(forn["balance"], -3800.0, places=2)
            self.assertEqual(forn["nature"], "C")

            # Excel export
            out_xlsx = os.path.join(tmp, "out.xlsx")
            export_balance_consolidation_to_excel(res, out_xlsx)
            wb = openpyxl.load_workbook(out_xlsx)
            self.assertEqual(
                wb.sheetnames,
                ["Balanco Consolidado", "Contas Unificadas", "Contas Exclusivas", "Resumo Empresas"],
            )
            wb.close()

    def test_consolidate_balance_http_endpoints(self):
        from fastapi.testclient import TestClient

        from app.auth import create_access_token
        from app.database import init_db
        from app.main import app
        from tests.support import create_test_user

        init_db()
        client = TestClient(app)
        headers = {"Authorization": f"Bearer {create_access_token(create_test_user())}"}

        emp_a = _build_balancete_xlsx([
            ["1", "1", "ATIVO", "100,00D", "50,00", "0,00", "150,00D"],
            ["10", "1.1.01", "Caixa", "100,00D", "50,00", "0,00", "150,00D"],
        ])
        emp_b = _build_balancete_xlsx([
            ["1", "1", "ATIVO", "200,00D", "0,00", "50,00", "150,00D"],
            ["10", "1.1.01", "Caixa", "200,00D", "0,00", "50,00", "150,00D"],
        ])

        resp = client.post(
            "/api/audit/consolidate-balance",
            headers=headers,
            files=[
                ("files", ("Emp1.xlsx", emp_a, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
                ("files", ("Emp2.xlsx", emp_b, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
            ],
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        payload = resp.json()
        self.assertEqual(payload["summary"]["companies_count"], 2)
        self.assertEqual(payload["summary"]["unified_accounts"], 2)

        exp = client.post("/api/audit/consolidate-balance/export-excel", headers=headers, json=payload)
        self.assertEqual(exp.status_code, 200)
        self.assertIn("spreadsheetml", exp.headers.get("content-type", ""))
        self.assertGreater(len(exp.content), 1000)


if __name__ == "__main__":
    unittest.main()
