import datetime as dt
import os
import tempfile
import unittest
import openpyxl


class TestDocCompareAndBankEnhancements(unittest.TestCase):
    def test_folha_vs_razao_salarios_matching_and_export(self):
        from app.engine.doc_compare_processor import (
            compare_folha_vs_razao_salarios,
            export_doc_compare_to_excel,
        )

        tmp_files = []
        try:
            # Build Relatório de Líquidos (07/26 and 08/26)
            wb_f = openpyxl.Workbook()
            ws_f = wb_f.active
            ws_f.title = "Relatório de Líquidos"
            ws_f.append([None, "07/26"])
            ws_f.append([None, "Nome do empregado", None, None, None, None, "Valor"])
            ws_f.append([None, "ALEXANDRA GABRIELA PIETRAGALA DA SILVA ALVES", None, None, None, 3734.89])
            ws_f.append([None, "ANA BEATRIZ MACHADO DIAS SANTANA", None, None, None, 3718.91])
            ws_f.append([None, "BRUNO CESAR DE CAMPOS", None, None, None, 1442.69])
            ws_f.append([None, "Empregados: 2", "Contribuintes: 1", "Total da Empresa:", 8896.49])
            ws_f.append([None, "08/26"])
            ws_f.append([None, "Nome do empregado", None, None, None, None, "Valor"])
            ws_f.append([None, "ELIANE CRISTINA DA SILVA", None, None, None, 1251.48])
            ws_f.append([None, "ALEXANDRA GABRIELA PIETRAGALA DA SILVA ALVES", None, None, None, 3564.74])
            f_folha = tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx")
            f_folha.close()
            wb_f.save(f_folha.name)
            tmp_files.append(f_folha.name)

            # Build Razão Salários (paid on 05/08/2026 and 04/09/2026)
            wb_r = openpyxl.Workbook()
            ws_r = wb_r.active
            ws_r.title = "Razão"
            ws_r.append(["Data", "Histórico", "Débito", "Crédito", "Saldo"])
            ws_r.append([None, "SALDO EM ABERTO DE MESES ANTERIORES", None, 3009.36, None])
            ws_r.append([dt.date(2026, 8, 5), "PAGAMENTO SALÁRIOS E ORDENADOS A PAGAR SALÁRIO: ALEXANDRA GABRIELA PI 05/08", 3734.89, None, None])
            ws_r.append([dt.date(2026, 8, 5), "PAGAMENTO SALÁRIOS E ORDENADOS A PAGAR SALÁRIO: ANA BEATRIZ SANTANA V 05/08", 3718.91, None, None])
            ws_r.append([dt.date(2026, 8, 5), "PAGAMENTO SALÁRIOS E ORDENADOS A PAGAR SALÁRIO: LUCIANA DA CRUZ COSTA 05/08", 1232.67, None, None])
            ws_r.append([dt.date(2026, 9, 4), "PAGAMENTO SALÁRIOS E ORDENADOS A PAGAR SALÁRIO: ALEXANDRA GABRIELA PI 04/09", 3564.74, None, None])
            f_razao = tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx")
            f_razao.close()
            wb_r.save(f_razao.name)
            tmp_files.append(f_razao.name)

            # Test normal order
            res = compare_folha_vs_razao_salarios(f_folha.name, "Folha.xlsx", f_razao.name, "Razao.xlsx")
            self.assertEqual(res["summary"]["conciliados"], 3)
            self.assertEqual(res["summary"]["so_doc_a"], 2)  # Bruno (07/26) + Eliane (08/26)
            self.assertEqual(res["summary"]["so_doc_b"], 1)  # Luciana (07/26)
            self.assertEqual(res["summary"]["divergentes_valor"], 0)

            # Test reversed upload order (auto-swap)
            res_rev = compare_folha_vs_razao_salarios(f_razao.name, "Razao.xlsx", f_folha.name, "Folha.xlsx")
            self.assertEqual(res_rev["summary"]["conciliados"], 3)

            # Test Excel export
            f_out = tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx")
            f_out.close()
            tmp_files.append(f_out.name)
            export_doc_compare_to_excel(res, f_out.name)
            wb_out = openpyxl.load_workbook(f_out.name)
            self.assertEqual(wb_out.sheetnames, ["Resumo por Competencia", "Divergencias", "Conciliacao Completa"])
            wb_out.close()
        finally:
            for p in tmp_files:
                if os.path.exists(p):
                    os.remove(p)

    def test_tarifas_sheet_and_d_plus_1_detection_and_only_divergences_excel(self):
        from app.engine.elyon_processor import (
            annotate_d_plus_1_matches,
            export_divergences_only_excel,
        )

        # D+1 Fri -> Mon clearing test
        raw = [
            {"date": "2026-11-06", "date_br": "06/11/2026", "side": "SO NO RELATORIO", "history": "PAGTO BOLETO X", "amount": -500.0},
            {"date": "2026-11-09", "date_br": "09/11/2026", "side": "SO NO EXTRATO", "history": "BOLETO PAGO X", "amount": -500.0},
        ]
        annotated = annotate_d_plus_1_matches(raw)
        self.assertIn("Possível D+1", annotated[0].get("d_plus_1_note", ""))
        self.assertIn("Possível D+1", annotated[1].get("d_plus_1_note", ""))

        # Export divergences only with bank fee separation
        payload = {
            "conferencia": [
                {"date": "2026-11-03", "date_br": "03/11/2026", "valor_extrato": -11.48, "valor_transformado": 0.0, "diferenca": -11.48, "status": "DIVERGENTE"},
                {"date": "2026-11-06", "date_br": "06/11/2026", "valor_extrato": 0.0, "valor_transformado": -500.0, "diferenca": 500.0, "status": "DIVERGENTE"},
                {"date": "2026-11-09", "date_br": "09/11/2026", "valor_extrato": -500.0, "valor_transformado": 0.0, "diferenca": -500.0, "status": "DIVERGENTE"},
            ],
            "extrato_items": [
                {"date": "2026-11-03", "date_br": "03/11/2026", "history": "TAR COBRANCA MENSAL", "amount": -11.48},
                {"date": "2026-11-03", "date_br": "03/11/2026", "history": "RENDIMENTOS REND PAGO APLIC AUT MAIS", "amount": 0.65},
                {"date": "2026-11-09", "date_br": "09/11/2026", "history": "BOLETO PAGO X", "amount": -500.0},
            ],
            "transformado": [
                {"date": "2026-11-06", "date_br": "06/11/2026", "history": "PAGAMENTO BOLETO X", "amount": -500.0},
            ],
        }
        f_out = tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx")
        f_out.close()
        try:
            export_divergences_only_excel(payload, f_out.name, right_label="Transformado")
            wb = openpyxl.load_workbook(f_out.name)
            self.assertIn("Dias Divergentes", wb.sheetnames)
            self.assertIn("Itens Divergentes", wb.sheetnames)
            self.assertIn("Tarifas e Rendimentos", wb.sheetnames)
            # Tarifas sheet has 2 bank charges (header + 2 rows + total = 4 rows)
            self.assertEqual(wb["Tarifas e Rendimentos"].max_row, 4)
            # Itens Divergentes has only the 2 operational items (with D+1 note)
            self.assertEqual(wb["Itens Divergentes"].max_row, 4)
            self.assertIn("Possível D+1", str(wb["Itens Divergentes"]["E2"].value))
            wb.close()
        finally:
            if os.path.exists(f_out.name):
                os.remove(f_out.name)


if __name__ == "__main__":
    unittest.main()
