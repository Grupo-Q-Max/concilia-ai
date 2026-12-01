"""
Comprehensive tests for pure-Python Excel (.xlsx) OLE Package Object embedding
and the upgraded Balance Sheet Reconciliation Excel exporter.
"""

import base64
import io
import os
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import openpyxl
from lxml import etree
from PIL import Image

backend_dir = Path(__file__).resolve().parent.parent
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from app.engine.ole_embedder import (
    CFB_MAGIC,
    CLSID_OLE_PACKAGE,
    DIFSECT,
    ENDOFCHAIN,
    FATSECT,
    FREESECT,
    MINI_SECTOR_SIZE,
    MINI_STREAM_CUTOFF,
    NS_MAIN,
    NS_MC,
    NS_PKG_REL,
    NS_REL,
    SECTOR_SIZE,
    build_ole_package_bin,
    render_ole_icon_png,
)
from app.engine.balance_sheet_exporter import export_balance_sheet_map_to_excel


# ==============================================================================
# INDEPENDENT MS-CFB v3 + Ole10Native VERIFIER (used solely by tests)
# ==============================================================================
def _parse_cfb_streams(cfb_bytes: bytes):
    """Independently parses an MS-CFB v3 file and returns (root_clsid, {name: bytes})."""
    assert cfb_bytes[:8] == CFB_MAGIC, "Invalid CFB magic"
    assert len(cfb_bytes) % SECTOR_SIZE == 0, "CFB length not multiple of 512"

    minor_v, major_v, byte_order, sec_shift, mini_shift = struct.unpack_from("<HHHHH", cfb_bytes, 0x18)
    assert major_v == 3 and byte_order == 0xFFFE and sec_shift == 9 and mini_shift == 6

    (
        num_dir_sec,
        num_fat_sec,
        dir_start,
        _tx_sig,
        mini_cutoff,
        minifat_start,
        num_minifat_sec,
        difat_start,
        num_difat_sec,
    ) = struct.unpack_from("<IIIIIIIII", cfb_bytes, 0x28)
    assert num_dir_sec == 0
    assert mini_cutoff == MINI_STREAM_CUTOFF

    def read_sector(sec_id: int) -> bytes:
        off = (sec_id + 1) * SECTOR_SIZE
        return cfb_bytes[off:off + SECTOR_SIZE]

    # Collect FAT sector IDs from header DIFAT[0..108] + DIFAT chain
    fat_sec_ids = list(struct.unpack_from("<109I", cfb_bytes, 0x4C))
    fat_sec_ids = [s for s in fat_sec_ids if s != FREESECT]

    cur_difat = difat_start
    difat_visited = 0
    while cur_difat not in (ENDOFCHAIN, FREESECT):
        blk = read_sector(cur_difat)
        entries = struct.unpack("<128I", blk)
        fat_sec_ids.extend(s for s in entries[:127] if s != FREESECT)
        cur_difat = entries[127]
        difat_visited += 1
        assert difat_visited <= num_difat_sec + 1
    assert difat_visited == num_difat_sec
    assert len(fat_sec_ids) == num_fat_sec

    # Build FAT array
    fat = []
    for fid in fat_sec_ids:
        fat.extend(struct.unpack("<128I", read_sector(fid)))

    # Validate FAT markers for FAT and DIFAT sectors
    for fid in fat_sec_ids:
        assert fat[fid] == FATSECT

    def read_chain(start_sec: int, size: int) -> bytes:
        out = bytearray()
        cur = start_sec
        seen = set()
        while cur not in (ENDOFCHAIN, FREESECT):
            assert cur not in seen, f"FAT cycle at {cur}"
            seen.add(cur)
            out.extend(read_sector(cur))
            cur = fat[cur]
        return bytes(out[:size])

    # Build MiniFAT
    minifat = []
    if minifat_start != ENDOFCHAIN and num_minifat_sec > 0:
        mf_raw = read_chain(minifat_start, num_minifat_sec * SECTOR_SIZE)
        minifat = list(struct.unpack(f"<{len(mf_raw) // 4}I", mf_raw))

    # Read Directory entries
    dir_raw = bytearray()
    cur = dir_start
    while cur not in (ENDOFCHAIN, FREESECT):
        dir_raw.extend(read_sector(cur))
        cur = fat[cur]

    entries = []
    for off in range(0, len(dir_raw), 128):
        e = dir_raw[off:off + 128]
        name_len = struct.unpack_from("<H", e, 0x40)[0]
        obj_type = e[0x42]
        if obj_type == 0:
            continue
        name = e[:max(0, name_len - 2)].decode("utf-16le")
        clsid = e[0x50:0x60]
        start_s = struct.unpack_from("<I", e, 0x74)[0]
        stream_sz = struct.unpack_from("<Q", e, 0x78)[0]
        entries.append((name, obj_type, clsid, start_s, stream_sz))

    root = entries[0]
    assert root[0] == "Root Entry" and root[1] == 0x05
    root_clsid = root[2]
    ministream = read_chain(root[3], root[4]) if root[4] > 0 else b""

    def read_mini_chain(start_ms: int, size: int) -> bytes:
        out = bytearray()
        cur_m = start_ms
        seen = set()
        while cur_m not in (ENDOFCHAIN, FREESECT):
            assert cur_m not in seen
            seen.add(cur_m)
            off = cur_m * MINI_SECTOR_SIZE
            out.extend(ministream[off:off + MINI_SECTOR_SIZE])
            cur_m = minifat[cur_m]
        return bytes(out[:size])

    streams = {}
    for name, obj_type, _clsid, start_s, sz in entries[1:]:
        if obj_type == 0x02:
            if sz < mini_cutoff:
                streams[name] = read_mini_chain(start_s, sz)
            else:
                streams[name] = read_chain(start_s, sz)
    return root_clsid, streams


def _parse_ole10native(native_bytes: bytes):
    """Independently parses \\x01Ole10Native and extracts (label, filename, raw_data)."""
    total_size = struct.unpack_from("<I", native_bytes, 0)[0]
    assert total_size == len(native_bytes) - 4

    pos = 4
    flags1 = struct.unpack_from("<H", native_bytes, pos)[0]
    assert flags1 == 0x0002
    pos += 2

    nul = native_bytes.index(b"\x00", pos)
    label = native_bytes[pos:nul].decode("cp1252")
    pos = nul + 1

    nul = native_bytes.index(b"\x00", pos)
    src_path = native_bytes[pos:nul].decode("cp1252")
    pos = nul + 1

    flags2, obj_type = struct.unpack_from("<HH", native_bytes, pos)
    assert flags2 == 0x0000 and obj_type == 0x0003
    pos += 4

    temp_len = struct.unpack_from("<I", native_bytes, pos)[0]
    pos += 4
    temp_path = native_bytes[pos:pos + temp_len - 1].decode("cp1252")
    pos += temp_len

    data_size = struct.unpack_from("<I", native_bytes, pos)[0]
    pos += 4
    raw_data = native_bytes[pos:pos + data_size]
    assert len(raw_data) == data_size
    return label, src_path, temp_path, raw_data


class TestOleEmbedder(unittest.TestCase):
    def test_cfb_roundtrip_small_file_ministream(self):
        pdf_bytes = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
        cfb = build_ole_package_bin("Extrato_0910_080241_02-11-2026.pdf", pdf_bytes)
        root_clsid, streams = _parse_cfb_streams(cfb)

        self.assertEqual(root_clsid, CLSID_OLE_PACKAGE)
        self.assertIn("\x01Ole", streams)
        self.assertIn("\x01CompObj", streams)
        self.assertIn("\x01Ole10Native", streams)
        self.assertEqual(len(streams["\x01Ole"]), 20)

        label, _src, _tmp, extracted = _parse_ole10native(streams["\x01Ole10Native"])
        self.assertEqual(label, "Extrato_0910_080241_02-11-2026.pdf")
        self.assertEqual(extracted, pdf_bytes)

    def test_cfb_roundtrip_medium_file_regular_sectors(self):
        # 128 KB binary file (> 4096 cutoff -> regular FAT sectors)
        big_bytes = bytes((i * 37) % 256 for i in range(128 * 1024))
        cfb = build_ole_package_bin("Comprovante_Bancário_Itaú.pdf", big_bytes)
        root_clsid, streams = _parse_cfb_streams(cfb)

        self.assertEqual(root_clsid, CLSID_OLE_PACKAGE)
        label, _src, _tmp, extracted = _parse_ole10native(streams["\x01Ole10Native"])
        self.assertEqual(label, "Comprovante_Bancário_Itaú.pdf")
        self.assertEqual(extracted, big_bytes)

    def test_cfb_roundtrip_large_file_with_difat(self):
        # > 7.2 MB requires > 109 FAT sectors, exercising DIFAT chaining!
        huge_bytes = b"A" * (7_300_000)
        cfb = build_ole_package_bin("Razao_Completo.xlsx", huge_bytes)
        root_clsid, streams = _parse_cfb_streams(cfb)
        self.assertEqual(root_clsid, CLSID_OLE_PACKAGE)
        label, _src, _tmp, extracted = _parse_ole10native(streams["\x01Ole10Native"])
        self.assertEqual(label, "Razao_Completo.xlsx")
        self.assertEqual(len(extracted), len(huge_bytes))
        self.assertEqual(extracted[:64], huge_bytes[:64])
        self.assertEqual(extracted[-64:], huge_bytes[-64:])

    def test_render_ole_icon_png_all_types(self):
        for fname in [
            "Extrato_0910_080241_02-11-2026.pdf",
            "Planilha_Apoio.xlsx",
            "Contrato.docx",
            "Recibo.png",
            "NFe_12345.xml",
            "Arquivo_Generico.bin",
        ]:
            png = render_ole_icon_png(fname)
            im = Image.open(io.BytesIO(png))
            self.assertEqual(im.format, "PNG")
            self.assertEqual(im.size, (116, 96))

    def test_export_excel_with_embedded_ole_objects(self):
        sample_pdf = b"%PDF-1.4\n%ConciliaAI Test PDF\n" + (b"0123456789" * 600) + b"\n%%EOF"
        sample_pdf_b64 = "data:application/pdf;base64," + base64.b64encode(sample_pdf).decode("ascii")
        sample_csv = b"Data;Historico;Valor\n31/12/2025;Saldo;130,00\n"
        sample_csv_b64 = base64.b64encode(sample_csv).decode("ascii")

        project_data = {
            "metadata": {
                "company_name": "EMPRESA OLE TESTE LTDA",
                "cnpj": "12.345.678/0001-90",
                "period": "01/01/2025 - 31/12/2025",
                "preparer": "Analista",
                "reviewer": "Revisor",
                "reconciliation_date": "31/12/2025",
            },
            "accounts": [
                {
                    "code": "10001",
                    "classification": "1.1.1.01.000001",
                    "description": "BANCO ITAU",
                    "initial_balance": 100.0,
                    "debit": 50.0,
                    "credit": 20.0,
                    "final_balance": 130.0,
                    "indicator": "D",
                    "is_analytical": True,
                    "group": 1,
                },
                {
                    "code": "20001",
                    "classification": "2.1.1.01.000001",
                    "description": "FORNECEDORES",
                    "initial_balance": -200.0,
                    "debit": 100.0,
                    "credit": 30.0,
                    "final_balance": -130.0,
                    "indicator": "C",
                    "is_analytical": True,
                    "group": 2,
                },
            ],
            "fichas": [
                {
                    "code": "10001",
                    "classification": "1.1.1.01.000001",
                    "description": "BANCO ITAU",
                    "balance_sheet_balance": 130.0,
                    "indicator": "D",
                    "items": [
                        {"id": "1", "date": "31/12/2025", "description": "SALDO CONFORME DOC. SUPORTE", "debit": 130.0, "credit": 0.0}
                    ],
                    "documents": [
                        {"id": "d1", "name": "Extrato_0910_080241_02-11-2026.pdf", "size": len(sample_pdf), "base64": sample_pdf_b64},
                        {"id": "d2", "name": "Apoio_Conciliacao.csv", "size": len(sample_csv), "base64": sample_csv_b64},
                    ],
                    "observations": "Extrato conferido com saldo bancário.",
                },
                {
                    "code": "20001",
                    "classification": "2.1.1.01.000001",
                    "description": "FORNECEDORES",
                    "balance_sheet_balance": -130.0,
                    "indicator": "C",
                    "items": [
                        {"id": "1", "date": "31/12/2025", "description": "SALDO CONFORME DOC. SUPORTE", "debit": 0.0, "credit": 130.0}
                    ],
                    "documents": [],
                    "support_doc_note": "Link SharePoint Razão Fornecedores",
                    "observations": "",
                },
            ],
        }

        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
            out_path = tmp.name

        try:
            export_balance_sheet_map_to_excel(project_data, out_path)

            # 1. Verify openpyxl can load the post-processed workbook without error
            wb = openpyxl.load_workbook(out_path, data_only=False)
            ws_10001 = wb["10001"]
            ws_20001 = wb["20001"]
            ws_idx = wb["Fichas de Conciliação"]

            # Verify cells, dropdown, and live formulas
            self.assertEqual(ws_10001["E28"].value, "SIM")
            self.assertIn("Extrato_0910_080241_02-11-2026.pdf", str(ws_10001["C28"].value))
            self.assertIn("Apoio_Conciliacao.csv", str(ws_10001["C28"].value))
            self.assertIn('UPPER(TRIM(E28))="SIM"', str(ws_10001["C9"].value))
            self.assertIn("C36", str(ws_10001["C9"].value))
            self.assertEqual(ws_10001["C36"].value, "Extrato conferido com saldo bancário.")
            self.assertGreaterEqual(len(ws_10001.data_validations.dataValidation), 1)

            self.assertEqual(ws_20001["E28"].value, "NÃO")
            self.assertEqual(ws_20001["C28"].value, "Link SharePoint Razão Fornecedores")

            # Verify Index sheet mirrors C36 and DOC. SUPORTE in col I
            self.assertIn("C36", str(ws_idx["H6"].value))
            self.assertIn("E28", str(ws_idx["I6"].value))

            # 2. Verify OOXML package structure, XML validity, XSD order, and OLE binary contents
            with zipfile.ZipFile(out_path, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("xl/embeddings/oleObject1.bin", names)
                self.assertIn("xl/embeddings/oleObject2.bin", names)
                self.assertIn("xl/media/image1.png", names)
                self.assertIn("xl/media/image2.png", names)
                self.assertIn("xl/drawings/vmlDrawing1.vml", names)
                self.assertIn("xl/drawings/_rels/vmlDrawing1.vml.rels", names)

                # Validate Content_Types has bin, vml, png
                ct_root = etree.fromstring(zf.read("[Content_Types].xml"))
                exts = {
                    el.get("Extension", "").lower()
                    for el in ct_root.findall("{http://schemas.openxmlformats.org/package/2006/content-types}Default")
                }
                self.assertTrue({"bin", "vml", "png"}.issubset(exts))

                # Validate sheet4 (10001) XML XSD element order: legacyDrawing before oleObjects
                sheet4_root = etree.fromstring(zf.read("xl/worksheets/sheet4.xml"))
                local_tags = [etree.QName(ch.tag).localname for ch in sheet4_root]
                self.assertIn("legacyDrawing", local_tags)
                self.assertIn("oleObjects", local_tags)
                self.assertLess(local_tags.index("legacyDrawing"), local_tags.index("oleObjects"))
                if "hyperlinks" in local_tags:
                    self.assertLess(local_tags.index("hyperlinks"), local_tags.index("legacyDrawing"))
                if "pageMargins" in local_tags:
                    self.assertLess(local_tags.index("pageMargins"), local_tags.index("legacyDrawing"))

                # Verify 2 <mc:AlternateContent> OLE objects on sheet 10001
                ole_objs = sheet4_root.find(f"{{{NS_MAIN}}}oleObjects")
                self.assertEqual(len(ole_objs.findall(f"{{{NS_MC}}}AlternateContent")), 2)

                # Verify VML XML parses cleanly
                vml_root = etree.fromstring(zf.read("xl/drawings/vmlDrawing1.vml"))
                self.assertIsNotNone(vml_root)

                # Verify all targets in sheet4.xml.rels resolve to existing archive entries
                s4_rels = etree.fromstring(zf.read("xl/worksheets/_rels/sheet4.xml.rels"))
                for rel in s4_rels:
                    target = rel.get("Target", "")
                    if target.startswith("../"):
                        resolved = "xl/" + target[3:]
                        self.assertIn(resolved, names, f"Missing target {resolved}")

                # Verify bit-for-bit PDF extraction from xl/embeddings/oleObject1.bin
                clsid1, streams1 = _parse_cfb_streams(zf.read("xl/embeddings/oleObject1.bin"))
                self.assertEqual(clsid1, CLSID_OLE_PACKAGE)
                lbl1, _, _, raw1 = _parse_ole10native(streams1["\x01Ole10Native"])
                self.assertEqual(lbl1, "Extrato_0910_080241_02-11-2026.pdf")
                self.assertEqual(raw1, sample_pdf)

                # Verify bit-for-bit CSV extraction from xl/embeddings/oleObject2.bin
                clsid2, streams2 = _parse_cfb_streams(zf.read("xl/embeddings/oleObject2.bin"))
                self.assertEqual(clsid2, CLSID_OLE_PACKAGE)
                lbl2, _, _, raw2 = _parse_ole10native(streams2["\x01Ole10Native"])
                self.assertEqual(lbl2, "Apoio_Conciliacao.csv")
                self.assertEqual(raw2, sample_csv)

                # Verify embedded PNG icons are valid images
                for img_path in ("xl/media/image1.png", "xl/media/image2.png"):
                    im = Image.open(io.BytesIO(zf.read(img_path)))
                    self.assertEqual(im.format, "PNG")
        finally:
            if os.path.exists(out_path):
                os.remove(out_path)


if __name__ == "__main__":
    unittest.main()
