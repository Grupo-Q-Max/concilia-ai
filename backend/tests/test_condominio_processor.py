import io
import os
import tempfile
import unittest
from datetime import date

import openpyxl
from reportlab.pdfgen import canvas

from app.engine.condominio_processor import (
    export_condominio_to_excel,
    infer_condo_name_from_filename,
    label_condominio_histories,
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
    def test_daily_collection_preserves_every_receipt_and_ignores_other_days_and_units(self):
        with tempfile.TemporaryDirectory() as directory:
            consolidated = os.path.join(directory, "consolidado.xlsx")
            statement = os.path.join(directory, "america.xlsx")
            output = os.path.join(directory, "resultado.xlsx")
            workbook = openpyxl.Workbook()
            sheet = workbook.active
            sheet.append(["HISTÓRICO", "DATA", "DÉBITO", "CRÉDITO"])
            components = [
                ("Taxa Condominio - Geral-Ref. Outubro/2026", 696.73),
                ("Utilidades / Consumo Água/saneamento Cond Geral-Utilidades - Consumo de água área comum", 112.57),
                ("Utilidades / Consumo energia elétrica Cond Geral-Utilidades - Energia elétrica área comum", 82.66),
                ("Cota Condominial", 12.34),
                ("Outras cobranças / Fundo de reserva", 7751.78),
            ]
            originals = [
                f"Boleto: 1234 / {history} - Unidade: Condomínio América Business Park / 409 - Obs: Cota Condomínio"
                for history, _ in components
            ]
            for history, (_, amount) in zip(originals, components):
                sheet.append([history, date(2026, 10, 1), amount, 0])
            sheet.append(["Boleto: 4321 / Outra data - Unidade: Condomínio América Business Park / 100",
                          date(2026, 10, 2), 8656.08, 0])
            sheet.append(["Boleto: 1234 / Outra unidade - Unidade: Condomínio Delta / 100",
                          date(2026, 10, 1), 8656.08, 0])
            workbook.save(consolidated)
            _make_extrato_xlsx(statement, [("01/10/2026", "Mov Tit Cob Disp 01/10S", 8656.08)])
            result = process_condominio_reconciliation(consolidated, "consolidado.xlsx", [
                (statement, "america.xlsx", "América Business Park"),
            ])
            condo = result["condominios"][0]
            self.assertEqual(condo["summary"]["encontrados_count"], 1)
            self.assertEqual(condo["summary"]["valor_encontrados"], 8656.08)
            match = condo["encontrados"][0]
            self.assertEqual(match["consolidated_items_count"], 5)
            labels = [
                "Taxa de condomínio", "Consumo de água da área comum", "Energia elétrica da área comum",
                "Taxa de condomínio", "Fundo de reserva",
            ]
            items = match["consolidated_items"]
            self.assertEqual([row["amount"] for row in items], [amount for _, amount in components])
            self.assertEqual([row["history_label"] for row in items], labels)
            recorded_histories = [f"RECEBIMENTO {original}" for original in originals]
            self.assertEqual([row["history"] for row in items], recorded_histories)
            for row in items:
                del row["history_label"]
            label_condominio_histories(result)
            self.assertEqual([row["history_label"] for row in items], labels)
            export_condominio_to_excel(result, output)
            exported = openpyxl.load_workbook(output, read_only=True)
            try:
                recorded = list(exported["Lançamento"].iter_rows(min_row=4, values_only=True))
                self.assertEqual([row[3] for row in recorded], [amount for _, amount in components])
                self.assertEqual([row[2] for row in recorded], recorded_histories)
                self.assertEqual([row[-1] for row in recorded], labels)
                by_history = {row[3]: (row[5], row[6]) for row in exported["Por histórico"].iter_rows(min_row=2, values_only=True)}
                self.assertEqual(by_history, {
                    "Taxa de condomínio": (2, 709.07),
                    "Consumo de água da área comum": (1, 112.57),
                    "Energia elétrica da área comum": (1, 82.66),
                    "Fundo de reserva": (1, 7751.78),
                })
            finally:
                exported.close()

    def test_general_statement_matches_named_units_by_day_and_keeps_ambiguous_lots_open(self):
        with tempfile.TemporaryDirectory() as directory:
            consolidated = os.path.join(directory, "consolidado.xlsx")
            filename = "10_2026 extratos cc e invest. cond. geral.pdf"
            statement = os.path.join(directory, filename)
            workbook = openpyxl.Workbook()
            sheet = workbook.active
            sheet.append(["HISTÓRICO", "DATA", "DÉBITO", "CRÉDITO"])
            items_by_day = {
                1: [("Taxa condomínio", 696.73), ("Consumo de água área comum", 112.57), ("Energia elétrica área comum", 82.66)],
                2: [("Taxa condomínio", 450.41), ("Taxa extraordinária", 49.59)],
                4: [("Juros", 70), ("Água", 30), ("Energia", 80), ("Multa", 20)],
                5: [("Taxa condomínio", 79.50), ("Energia elétrica", 20.50)],
            }
            for day, items in items_by_day.items():
                for index, (history, amount) in enumerate(items):
                    unit = " - Unidade: Condomínio América Business Park / E-409" if day != 5 else ""
                    if day == 2 and index == 1:
                        unit = " - Unidade: Condomínio Delta / A-105"
                    sheet.append([f"Boleto: 107232{day} / {history}{unit}", date(2026, 10, day), amount, 0])
            sheet.append(["Boleto: 1098420 / Outro recebimento do dia", date(2026, 10, 1), 950, 0])
            workbook.save(consolidated)
            workbook.close()

            pdf = canvas.Canvas(statement)
            lines = [
                "extrato mensal out 2026",
                "Conta Corrente | Movimentação",
                "Data Descrição Entradas R$ Saídas R$ Saldo",
                "01/10 Mov Tit Cob Disp 01/10S 891,96",
                "02/10 Mov. Tít. Cobr. Disp. 02/10S 500,00",
                "03/10 Mov Tit Cob Disp 03/10S 500,00",
                "04/10 Mov Tit Cob Disp 04/10S 100,00",
                "05/10 Mov Tit Cob Disp 05/10S 100,00",
            ]
            for index, line in enumerate(lines):
                pdf.drawString(30, 770 - 20 * index, line)
            pdf.save()

            report = process_condominio_reconciliation(consolidated, "consolidado.xlsx", [(statement, filename, None)])
            condo = report["condominios"][0]
            self.assertEqual(condo["name"], "Geral")
            found = {row["date_br"]: row for row in condo["encontrados"]}
            self.assertEqual(list(found), ["01/10/2026", "02/10/2026", "05/10/2026"])
            self.assertEqual(
                [item["amount"] for item in found["01/10/2026"]["consolidated_items"]],
                [696.73, 112.57, 82.66],
            )
            self.assertEqual(
                [item["amount"] for item in found["02/10/2026"]["consolidated_items"]],
                [450.41, 49.59],
            )
            missing = {row["date_br"]: row for row in condo["nao_encontrados"]}
            self.assertEqual(list(missing), ["03/10/2026", "04/10/2026"])
            self.assertIn("mais de um agrupamento", missing["04/10/2026"]["observation"])

    def test_general_statement_does_not_take_named_receipts_from_other_statements(self):
        with tempfile.TemporaryDirectory() as directory:
            consolidated = os.path.join(directory, "consolidado.xlsx")
            general = os.path.join(directory, "geral.xlsx")
            named = os.path.join(directory, "america.xlsx")
            workbook = openpyxl.Workbook()
            sheet = workbook.active
            sheet.append(["HISTÓRICO", "DATA", "DÉBITO", "CRÉDITO"])
            for label, amount in (("Taxa condomínio", 696.73), ("Consumo de água área comum", 112.57)):
                sheet.append([f"Boleto: 1072327 / {label} - Unidade: Condomínio América Business Park / E-409",
                              date(2026, 10, 1), amount, 0])
            workbook.save(consolidated)
            workbook.close()
            rows = [("01/10/2026", "Mov Tit Cob Disp 01/10S", 809.30)]
            _make_extrato_xlsx(general, rows)
            _make_extrato_xlsx(named, rows)
            report = process_condominio_reconciliation(consolidated, "consolidado.xlsx", [
                (general, "geral.xlsx", None), (named, "america.xlsx", "América Business Park"),
            ])
            self.assertEqual(len(report["condominios"][0]["nao_encontrados"]), 1)
            self.assertEqual(report["condominios"][1]["summary"]["valor_encontrados"], 809.30)

    def test_infer_condo_name_from_filename(self):
        self.assertEqual(
            infer_condo_name_from_filename("09_2026 extratos cc e invest. philadelphia 1.pdf"),
            "Philadelphia",
        )
        self.assertEqual(
            infer_condo_name_from_filename("09_2026 extratos cc e invest. atlanta.pdf"),
            "Atlanta",
        )

    def test_four_parts_on_different_dates_and_collection_fee_with_mapping(self):
        with tempfile.TemporaryDirectory() as folder:
            consolidated = os.path.join(folder, "consolidado.xlsx")
            statement = os.path.join(folder, "Atlanta.xlsx")
            output = os.path.join(folder, "lancamentos.xlsx")
            workbook = openpyxl.Workbook()
            sheet = workbook.active
            sheet.append(["Documento", "Data", "Valor Débito", "Valor Crédito"])
            for date, amount in [("03/02/2026", 100), ("11/06/2026", 180), ("10/10/2026", 290), ("15/12/2026", 430)]:
                sheet.append(["Obra Atlanta", date, 0, amount])
            for i in range(130):
                sheet.append([f"Obra Atlanta ajuste {i}", "12/09/2026", 0, 0.02])
            workbook.save(consolidated)
            _make_extrato_xlsx(statement, [("12/09/2026", "Obra", -1000), ("12/09/2026", "Tar. / Custas Cob.", -12.50)])

            result = process_condominio_reconciliation(consolidated, "consolidado.xlsx", [(statement, "Atlanta.xlsx", None)])
            condo = result["condominios"][0]
            self.assertEqual(len(condo["propostas"]), 1)
            self.assertEqual(condo["propostas"][0]["consolidated_date_br"], "03/02/2026, 11/06/2026, 10/10/2026, 15/12/2026")
            self.assertEqual(condo["propostas"][0]["consolidated_items_count"], 4)
            result["mapping_rules"] = [{"keyword": "tar/custas", "standard_history": "Outra descrição", "debit_account": "42"}]
            export_condominio_to_excel(result, output)
            exported = openpyxl.load_workbook(output, read_only=True)
            try:
                row = next(r for r in exported["Lançamento"].iter_rows(min_row=4, values_only=True) if r[3] == -12.50)
                self.assertEqual(row[2], "PAGAMENTO Tar/Custas Cobrança")
                self.assertEqual(row[6], "42")
            finally:
                exported.close()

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
                    ("15/09/2026", "TAR/CUSTAS COBRANCA", -12.50),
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
                ["Resumo", "Lançamento", "Por histórico", "Philadelphia", "Atlanta", "Não Encontrados (Todos)"],
            )
            ws_lanc = wb["Lançamento"]
            lanc_hists = [ws_lanc.cell(r, 3).value for r in range(4, ws_lanc.max_row + 1)]
            self.assertIn("Rend Pago Aplic Aut Mais", lanc_hists)
            self.assertIn("Apl Aplic Aut Mais", lanc_hists)
            self.assertIn("Res Aplic Aut Mais", lanc_hists)
            fee_row = lanc_hists.index("PAGAMENTO Tar/Custas Cobrança") + 4
            self.assertEqual(ws_lanc.cell(fee_row, 4).value, -12.50)
            self.assertEqual(ws_lanc.cell(fee_row, 5).value, "TARIFA BANCÁRIA (EXTRATO)")
            self.assertIn("PROPOSTA PENDENTE", [row[4] for row in ws_lanc.iter_rows(min_row=4, values_only=True)])
            wb.close()

    def test_proposes_pairs_and_triples_beyond_the_closest_candidates(self):
        with tempfile.TemporaryDirectory() as td:
            cons_path = os.path.join(td, "Consolidado.xlsx")
            extrato_path = os.path.join(td, "Atlanta.xlsx")
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.append(["Documento", "Data", "Valor Débito", "Valor Crédito"])
            for i in range(125):
                ws.append([f"Pagamento Atlanta {i}", "11/09/2026", 0, 10])
                ws.append([f"Recebimento Atlanta {i}", "11/09/2026", 10, 0])
            ws.append(["Instalação etapa 1", "01/06/2026", 0, 300])
            ws.append(["Instalação etapa 2", "01/12/2026", 0, 200])
            ws.append(["Repasse etapa 1", "02/06/2026", 100, 0])
            ws.append(["Repasse etapa 2", "03/07/2026", 250, 0])
            ws.append(["Repasse etapa 3", "04/12/2026", 300, 0])
            ws.append(["Ajuste etapa 1", "01/06/2026", 0, 0.35])
            ws.append(["Ajuste etapa 2", "01/12/2026", 0, 0.35])
            wb.save(cons_path)
            _make_extrato_xlsx(extrato_path, [
                ("12/09/2026", "Instalação", -500),
                ("12/09/2026", "Repasse", 650),
                ("12/09/2026", "Ajuste", -0.70),
            ])

            result = process_condominio_reconciliation(
                cons_path, "Consolidado.xlsx", [(extrato_path, "Atlanta.xlsx", None)]
            )

            condo = result["condominios"][0]
            proposed_dates = {
                p["amount"]: sorted(item["date_br"] for item in p["proposed_items"])
                for p in condo["propostas"]
            }
            self.assertEqual(proposed_dates, {
                -500: ["01/06/2026", "01/12/2026"],
                650: ["02/06/2026", "03/07/2026", "04/12/2026"],
                -0.70: ["01/06/2026", "01/12/2026"],
            })
            self.assertFalse(condo["encontrados"])
            self.assertFalse(condo["nao_encontrados"])

    def test_proposals_do_not_reuse_a_transaction_matched_in_another_statement(self):
        with tempfile.TemporaryDirectory() as td:
            cons_path = os.path.join(td, "Consolidado.xlsx")
            atl_path = os.path.join(td, "Atlanta.xlsx")
            phil_path = os.path.join(td, "Philadelphia.xlsx")
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.append(["Documento", "Data", "Valor Débito", "Valor Crédito"])
            ws.append(["Manutenção Philadelphia", "13/09/2026", 0, 300])
            ws.append(["Manutenção Atlanta", "12/09/2026", 0, 200])
            ws.append(["Instalação etapa 1", "01/06/2026", 0, 250])
            ws.append(["Instalação etapa 2", "01/12/2026", 0, 250])
            wb.save(cons_path)
            _make_extrato_xlsx(atl_path, [("12/09/2026", "Manutenção", -500)])
            _make_extrato_xlsx(phil_path, [("13/09/2026", "Manutenção", -300)])

            result = process_condominio_reconciliation(
                cons_path,
                "Consolidado.xlsx",
                [(atl_path, "Atlanta.xlsx", None), (phil_path, "Philadelphia.xlsx", None)],
            )

            atlanta, philadelphia = result["condominios"]
            self.assertEqual(len(philadelphia["encontrados"]), 1)
            self.assertEqual(len(atlanta["propostas"]), 1)
            self.assertEqual(
                [item["amount"] for item in atlanta["propostas"][0]["proposed_items"]], [-250, -250]
            )

    def test_api_condominio_endpoints(self):
        from fastapi.testclient import TestClient
        from app.main import app
        from tests.support import auth_headers, create_test_user

        client = TestClient(app, headers=auth_headers(create_test_user()))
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
            condo = payload["condominios"][0]
            self.assertEqual(condo["name"], "Atlanta Custom")
            self.assertEqual(payload["summary"]["total_encontrados"], 1)
            self.assertEqual(payload["summary"]["total_propostas"], 1)

            proposal = condo["propostas"].pop()
            approved = {
                key: value for key, value in proposal.items() if key not in ("id", "proposed_items")
            }
            approved["match_type"] = f"Aprovado • {proposal['match_type']}"
            condo["encontrados"].append(approved)
            condo["summary"].update(encontrados_count=2, propostas_count=0, pct_encontrados=100)
            payload["summary"].update(total_encontrados=2, total_propostas=0, pct_encontrados=100)

            exp_resp = client.post("/api/bank/companies/condominio/export-excel", json=payload)
            self.assertEqual(exp_resp.status_code, 200)
            wb = openpyxl.load_workbook(io.BytesIO(exp_resp.content))
            self.assertIn("Atlanta Custom", wb.sheetnames)
            rows = list(wb["Lançamento"].iter_rows(min_row=4, values_only=True))
            approved_row = next(row for row in rows if row[3] == 31133.88)
            self.assertEqual(approved_row[2], proposal["consolidated_history"])
            self.assertEqual(approved_row[4], "ENCONTRADO")
            self.assertIn("Aprovado", approved_row[5])
            wb.close()

    def test_day08_multi_boleto_collection_with_duplicate_unit_amounts_and_noise(self):
        with tempfile.TemporaryDirectory() as directory:
            consolidated = os.path.join(directory, "consolidado.xlsx")
            statement = os.path.join(directory, "10_2026 extratos cc e invest. cond. geral.xlsx")
            output = os.path.join(directory, "resultado.xlsx")

            wb = openpyxl.Workbook()
            ws = wb.active
            ws.append(["HISTÓRICO", "DATA", "DÉBITO", "CRÉDITO"])
            # Exact Day 08 rows: Boleto 1072363 (9 rows = 2595.45) + Boleto 1072364 (3 rows = 868.03) = 3463.48
            day08_expected = [
                ("Boleto: 1072363 / Taxa Condominio - Geral-Ref. Outubro/2026 - Unidade: Condomínio América Business Park / E-505- Obs: Cota Condomínio Geral Ref. Outubro/2026 / Pagador: Banco Santander (Brasil) S.A.", 678.05),
                ("Boleto: 1072363 / Taxa Condominio - Geral-Ref. Outubro/2026 - Unidade: Condomínio América Business Park / E-506- Obs: Cota Condomínio Geral Ref. Outubro/2026 / Pagador: Banco Santander (Brasil) S.A.", 674.65),
                ("Boleto: 1072363 / Taxa Condominio - Geral-Ref. Outubro/2026 - Unidade: Condomínio América Business Park / E-507- Obs: Cota Condomínio Geral Ref. Outubro/2026 / Pagador: Banco Santander (Brasil) S.A.", 674.65),
                ("Boleto: 1072363 / Utilidades / Consumo Água/saneamento Cond Geral-Utilidades - Consumo de água área comum - Unidade: Condomínio América Business Park / E-505- Obs: Cota Condomínio Geral Ref. Outubro/2026 / Pagador: Banco Santander (Brasil) S.A.", 109.55),
                ("Boleto: 1072363 / Utilidades / Consumo Água/saneamento Cond Geral-Utilidades - Consumo de água área comum - Unidade: Condomínio América Business Park / E-506- Obs: Cota Condomínio Geral Ref. Outubro/2026 / Pagador: Banco Santander (Brasil) S.A.", 109.01),
                ("Boleto: 1072363 / Utilidades / Consumo Água/saneamento Cond Geral-Utilidades - Consumo de água área comum - Unidade: Condomínio América Business Park / E-507- Obs: Cota Condomínio Geral Ref. Outubro/2026 / Pagador: Banco Santander (Brasil) S.A.", 109.01),
                ("Boleto: 1072363 / Utilidades / Consumo energia elétrica Cond Geral-Utilidades - Energia elétrica área comum - Unidade: Condomínio América Business Park / E-505- Obs: Cota Condomínio Geral Ref. Outubro/2026 / Pagador: Banco Santander (Brasil) S.A.", 80.43),
                ("Boleto: 1072363 / Utilidades / Consumo energia elétrica Cond Geral-Utilidades - Energia elétrica área comum - Unidade: Condomínio América Business Park / E-506- Obs: Cota Condomínio Geral Ref. Outubro/2026 / Pagador: Banco Santander (Brasil) S.A.", 80.05),
                ("Boleto: 1072363 / Utilidades / Consumo energia elétrica Cond Geral-Utilidades - Energia elétrica área comum - Unidade: Condomínio América Business Park / E-507- Obs: Cota Condomínio Geral Ref. Outubro/2026 / Pagador: Banco Santander (Brasil) S.A.", 80.05),
                ("Boleto: 1072364 / Taxa Condominio - Geral-Ref. Outubro/2026 - Unidade: Condomínio América Business Park / E-508- Obs: Cota Condomínio Geral Ref. Outubro/2026 / Pagador: Banco Santander (Brasil) S.A.", 678.04),
                ("Boleto: 1072364 / Utilidades / Consumo Água/saneamento Cond Geral-Utilidades - Consumo de água área comum - Unidade: Condomínio América Business Park / E-508- Obs: Cota Condomínio Geral Ref. Outubro/2026 / Pagador: Banco Santander (Brasil) S.A.", 109.55),
                ("Boleto: 1072364 / Utilidades / Consumo energia elétrica Cond Geral-Utilidades - Energia elétrica área comum - Unidade: Condomínio América Business Park / E-508- Obs: Cota Condomínio Geral Ref. Outubro/2026 / Pagador: Banco Santander (Brasil) S.A.", 80.44),
            ]
            for hist, amt in day08_expected:
                ws.append([hist, date(2026, 10, 8), amt, 0])
            # Extra same-day Boleto with identical unit amounts (674.65 / 109.01 / 80.05) that would make row-level matching ambiguous
            ws.append(["Boleto: 1072365 / Taxa Condominio - Geral-Ref. Outubro/2026 - Unidade: Condomínio América Business Park / E-509", date(2026, 10, 8), 674.65, 0])
            ws.append(["Boleto: 1072365 / Utilidades / Consumo Água/saneamento Cond Geral-Utilidades - Consumo de água área comum - Unidade: Condomínio América Business Park / E-509", date(2026, 10, 8), 109.01, 0])
            ws.append(["Boleto: 1072365 / Utilidades / Consumo energia elétrica Cond Geral-Utilidades - Energia elétrica área comum - Unidade: Condomínio América Business Park / E-509", date(2026, 10, 8), 80.05, 0])
            wb.save(consolidated)

            _make_extrato_xlsx(
                statement,
                [
                    ("08/10/2026", "Mov Tít Cob Disp 08/10S", 3463.48),
                    ("08/10/2026", "Tar/Custas Cobrança", -9.84),
                    ("08/10/2026", "Res Aplic Aut Mais", 101002.86),
                    ("08/10/2026", "Rend Pago Aplic Aut Mais", 17.59),
                ],
            )

            res = process_condominio_reconciliation(
                consolidated,
                "consolidado.xlsx",
                [(statement, "10_2026 extratos cc e invest. cond. geral.xlsx", None)],
            )
            condo = res["condominios"][0]
            self.assertEqual(condo["summary"]["encontrados_count"], 1)
            self.assertEqual(condo["summary"]["nao_encontrados_count"], 0)
            self.assertEqual(condo["summary"]["rendimentos_count"], 3)
            match = condo["encontrados"][0]
            self.assertEqual(match["amount"], 3463.48)
            self.assertEqual(match["consolidated_items_count"], 12)
            self.assertEqual(round(sum(i["amount"] for i in match["consolidated_items"]), 2), 3463.48)

            export_condominio_to_excel(res, output)
            exported = openpyxl.load_workbook(output, read_only=True)
            try:
                lanc_found = [
                    r for r in exported["Lançamento"].iter_rows(min_row=4, values_only=True)
                    if r[4] == "ENCONTRADO"
                ]
                self.assertEqual(len(lanc_found), 12)
                by_history = {
                    r[3]: (r[5], round(float(r[6]), 2))
                    for r in exported["Por histórico"].iter_rows(min_row=2, values_only=True)
                }
                self.assertEqual(
                    by_history,
                    {
                        "Taxa de condomínio": (4, 2705.39),
                        "Consumo de água da área comum": (4, 437.12),
                        "Energia elétrica da área comum": (4, 320.97),
                    },
                )
            finally:
                exported.close()


if __name__ == "__main__":
    unittest.main()
