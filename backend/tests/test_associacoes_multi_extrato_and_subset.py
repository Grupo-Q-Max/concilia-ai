import os
import tempfile
import unittest
import openpyxl


class TestAssociacoesMultiExtratoAndSubsetSum(unittest.TestCase):
    def test_same_day_subset_sum_reconciles_sispag_group(self):
        from app.engine.elyon_processor import compute_divergent_items

        extrato = [
            {"date": "2026-11-03", "date_br": "03/11/2026", "history": "SISPAG FORNECEDORES", "amount": -2775.65},
            {"date": "2026-11-03", "date_br": "03/11/2026", "history": "TAR COBRANCA MENSAL", "amount": -11.48},
            {"date": "2026-11-03", "date_br": "03/11/2026", "history": "RENDIMENTOS REND PAGO APLIC AUT MAIS", "amount": 0.65},
        ]
        transformado = [
            {"date": "2026-11-03", "date_br": "03/11/2026", "history": "PAGAMENTO Consultoria/Serviços - NF:388 - LBS SINALIZAÇÃO LTDA", "amount": -688.50},
            {"date": "2026-11-03", "date_br": "03/11/2026", "history": "PAGAMENTO Suprimentos e Materiais - NF:6529 - PANIFICADORA PARQUE", "amount": -172.69},
            {"date": "2026-11-03", "date_br": "03/11/2026", "history": "PAGAMENTO Suprimentos e Materiais para escritório - NF:04459752", "amount": -1914.46},
        ]

        divergent = compute_divergent_items(extrato, transformado)
        # -688.50 + -172.69 + -1914.46 == -2775.65 -> all 4 items reconciled!
        # Only TAR COBRANCA MENSAL (-11.48) and RENDIMENTOS (+0.65) remain divergent.
        self.assertEqual(len(divergent), 2)
        amounts = sorted(round(d["amount"], 2) for d in divergent)
        self.assertEqual(amounts, [-11.48, 0.65])

    def test_ok_day_with_74_boletos_produces_zero_divergent_items(self):
        from app.engine.elyon_processor import compute_divergent_items

        # 74 transformed boleto items summing to 588781.33 vs 1 BOLETOS RECEBIDOS 588781.33
        boletos = [
            {"date": "2026-10-14", "date_br": "14/10/2026", "history": f"RECEBIMENTO Boleto 1070498 #{i}", "amount": 7956.50}
            for i in range(73)
        ]
        # Adjust last item so exact total is 588781.33
        rem = round(588781.33 - 73 * 7956.50, 2)
        boletos.append({"date": "2026-10-14", "date_br": "14/10/2026", "history": "RECEBIMENTO Boleto 1070498 #74", "amount": rem})

        extrato_ok = [
            {"date": "2026-10-14", "date_br": "14/10/2026", "history": "BOLETOS RECEBIDOS 14/10S", "amount": 588781.33},
        ]
        self.assertEqual(compute_divergent_items(extrato_ok, boletos), [])

        # Even if there is an extra bank fee (-11.48) on the same day, the 74 positive boletos still match!
        extrato_with_fee = extrato_ok + [
            {"date": "2026-10-14", "date_br": "14/10/2026", "history": "TAR COBRANCA", "amount": -11.48},
        ]
        div_fee = compute_divergent_items(extrato_with_fee, boletos)
        self.assertEqual(len(div_fee), 1)
        self.assertEqual(round(div_fee[0]["amount"], 2), -11.48)

    def test_multiple_extrato_files_merged_simultaneously(self):
        from app.engine.associacoes_processor import process_associacoes_files

        tmp_paths = []
        try:
            # 1) Planilha Consolidada com mês 10 e mês 11
            wb_rel = openpyxl.Workbook()
            ws = wb_rel.active
            ws.title = "Lancamentos"
            ws.append(["HISTÓRICO", "DATA", "DÉBITO", "CRÉDITO"])
            ws.append(["FORNECEDOR OUTUBRO", "02/10/2026", 0, 1600.00])
            ws.append(["FORNECEDOR NOVEMBRO", "03/11/2026", 0, 2775.65])
            f_rel = tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx")
            f_rel.close()
            wb_rel.save(f_rel.name)
            tmp_paths.append(f_rel.name)

            # 2) Extrato mês 10
            wb_e10 = openpyxl.Workbook()
            ws10 = wb_e10.active
            ws10.title = "Extrato"
            ws10.append(["DATA", "HISTORICO", "", "", "VALOR"])
            ws10.append(["02/10/2026", "PAGTO OUTUBRO", "", "", -1600.00])
            f_e10 = tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx")
            f_e10.close()
            wb_e10.save(f_e10.name)
            tmp_paths.append(f_e10.name)

            # 3) Extrato mês 11
            wb_e11 = openpyxl.Workbook()
            ws11 = wb_e11.active
            ws11.title = "Extrato"
            ws11.append(["DATA", "HISTORICO", "", "", "VALOR"])
            ws11.append(["03/11/2026", "SISPAG FORNECEDORES", "", "", -2775.65])
            f_e11 = tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx")
            f_e11.close()
            wb_e11.save(f_e11.name)
            tmp_paths.append(f_e11.name)

            res = process_associacoes_files(
                [(f_rel.name, "assoc_10_11.xlsx")],
                extrato_paths=[f_e10.name, f_e11.name],
            )
            self.assertTrue(res["has_extrato"])
            self.assertEqual(res["summary"]["extrato_files_count"], 2)
            self.assertEqual(res["summary"]["count_extrato"], 2)
            self.assertEqual(res["summary"]["days_ok"], 2)
            self.assertEqual(res["summary"]["days_divergent"], 0)
            self.assertEqual(round(res["summary"]["total_diferenca"], 2), 0.0)
        finally:
            for p in tmp_paths:
                if os.path.exists(p):
                    os.remove(p)


if __name__ == "__main__":
    unittest.main()
