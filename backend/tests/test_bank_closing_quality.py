import importlib.util
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

from app.engine.bank_extractor import parse_bank_statement_file
from app.engine.bank_reconciler import run_bank_reconciliation
from app.engine.document_ocr import ReviewRequired


class TestBankClosingQuality(TestCase):
    def test_opening_mismatch_prevents_full_close(self):
        statement = {
            "initial_balance": "100", "final_balance": "200",
            "transactions": [{"trans_date": "2026-11-10", "amount": "100", "history": "PIX Teste"}],
        }
        ledger = [{"trans_date": "2026-11-10", "trans_type": "DEBIT", "amount": "100", "history": "PIX Teste"}]
        result = run_bank_reconciliation(statement, ledger, Decimal(150), Decimal(200))
        self.assertEqual(result["saldos"]["initial"]["difference"], "50.00")
        self.assertEqual(result["final_position"]["status"], "DIVERGENTE")

    def test_duplicates_and_missing_dates_require_review(self):
        statement = {
            "initial_balance": "100", "final_balance": "200",
            "transactions": [
                {"trans_date": "2026-11-10", "amount": "100"},
                {"trans_date": "", "amount": "-10"},
            ],
        }
        ledger = [
            {"trans_date": "2026-11-10", "trans_type": "DEBIT", "amount": "100", "history": "Pessoa A"},
            {"trans_date": "2026-11-10", "trans_type": "DEBIT", "amount": "100", "history": "Pessoa B"},
            {"trans_date": "2026-11-10", "trans_type": "CREDIT", "amount": "10"},
        ]
        result = run_bank_reconciliation(statement, ledger, Decimal(100), Decimal(200))
        self.assertEqual(result["movements_summary"]["conciliated_items"], 0)
        self.assertEqual(result["movements_summary"]["pending_ledger_items"], 3)
        self.assertEqual(result["final_position"]["status"], "CONCILIADO_COM_RESSALVAS")

    def test_group_with_multiple_compositions_stays_pending(self):
        statement = {"transactions": [{"trans_date": "2026-11-17", "amount": "-100"}]}
        ledger = [
            {"trans_date": "2026-11-10", "trans_type": "CREDIT", "amount": str(amount)}
            for amount in (30, 70, 40, 60)
        ]
        result = run_bank_reconciliation(statement, ledger, Decimal(0), Decimal(0))
        self.assertFalse(any(row["matched_type"] == "AGRUPADO_N_1" for row in result["movements"]))

    @skipUnless(importlib.util.find_spec("rapidocr"), "RapidOCR não instalado no ambiente local")
    def test_scanned_generic_final_balance_is_checked_on_resubmission(self):
        from PIL import Image, ImageDraw, ImageFont
        from reportlab.lib.utils import ImageReader
        from reportlab.pdfgen import canvas

        lines = (
            "BANCO EXEMPLO", "Periodo 01/10/2026 a 31/10/2026", "Saldo anterior 1.000,00",
            "05/10/2026 RECEBIMENTO TESTE 150,00", "09/10/2026 PAGAMENTO TESTE 50,00-",
            "Saldo final 1.200,00",
        )
        image = Image.new("RGB", (1450, 640), "white")
        draw = ImageDraw.Draw(image)
        for row, line in enumerate(lines):
            draw.text((45, 25 + row * 85), line, fill="black", font=ImageFont.load_default(size=40))
        with TemporaryDirectory() as directory:
            path = Path(directory) / "extrato.pdf"
            pdf = canvas.Canvas(str(path), pagesize=(725, 320))
            pdf.drawImage(ImageReader(image), 0, 0, 725, 320)
            pdf.save()
            with self.assertRaises(ReviewRequired) as raised:
                parse_bank_statement_file(str(path), require_review=True)
            pending = raised.exception
            self.assertEqual(pending.balance_check["difference"], "-100.00")
            result = parse_bank_statement_file(str(path), scan_review=pending.review.model_dump_json())
            self.assertEqual(result["reported_final_balance"], Decimal("1200.00"))
            self.assertEqual(result["scan_balance_check"]["calculated"], "1100.00")
