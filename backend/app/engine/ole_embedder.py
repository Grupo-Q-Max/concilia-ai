"""
CONCILIA AI - Pure-Python Excel (.xlsx) OLE Package Object Embedder

Embeds arbitrary supporting documents (PDF, XLSX, DOCX, PNG, JPG, XML, etc.)
directly inside an .xlsx workbook as genuine Microsoft Excel OLE Package Objects
(displayed as crisp square file icons with filename labels — identical to
Excel's "Inserir > Objeto > Criar do arquivo > Exibir como ícone").

Double-clicking any embedded icon in Microsoft Excel opens the attached file
via Windows OLE Packager (CLSID {0003000C-0000-0000-C000-000000000046}) with
zero macros required (100% pure .xlsx, no security warnings).
"""

from __future__ import annotations

import base64
import io
import math
import os
import re
import struct
import zipfile
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from lxml import etree

try:
    from PIL import Image, ImageDraw, ImageFont
    HAS_PIL = True
except Exception:
    HAS_PIL = False


# ==============================================================================
# CONSTANTS: MS-CFB (OLE2) & OOXML
# ==============================================================================
CFB_MAGIC = b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1"
SECTOR_SIZE = 512
MINI_SECTOR_SIZE = 64
MINI_STREAM_CUTOFF = 4096

FREESECT = 0xFFFFFFFF
ENDOFCHAIN = 0xFFFFFFFE
FATSECT = 0xFFFFFFFD
DIFSECT = 0xFFFFFFFC
NOSTREAM = 0xFFFFFFFF

# CLSID {0003000C-0000-0000-C000-000000000046} = OLE Package ("Package")
CLSID_OLE_PACKAGE = b"\x0C\x00\x03\x00\x00\x00\x00\x00\xC0\x00\x00\x00\x00\x00\x00\x46"

EMU_PER_PX = 9525

NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
NS_X14 = "http://schemas.microsoft.com/office/spreadsheetml/2009/9/main"
NS_XDR = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
NS_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
NS_CT = "http://schemas.openxmlformats.org/package/2006/content-types"

REL_TYPE_OLE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/oleObject"
REL_TYPE_VML = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/vmlDrawing"
REL_TYPE_IMG = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"


@dataclass
class EmbeddedDocumentSpec:
    """Represents one supporting document to embed as an OLE object on a sheet."""
    sheet_name: str
    filename: str
    data: bytes = b""
    start_row_0: int = 28      # 0-based Excel row (28 = row 29)
    start_col_0: int = 2       # 0-based Excel col (2 = col C)
    slot_index: int = 0        # Horizontal/grid slot inside the drop zone
    max_per_row: int = 5       # Icons per horizontal row inside C..E box
    file_path: Optional[str] = None


def _spec_has_content(sp: EmbeddedDocumentSpec) -> bool:
    if sp.data:
        return True
    return bool(sp.file_path and os.path.isfile(sp.file_path) and os.path.getsize(sp.file_path) > 0)


def _read_spec_bytes(sp: EmbeddedDocumentSpec) -> bytes:
    if sp.data:
        return sp.data
    if sp.file_path and os.path.isfile(sp.file_path):
        with open(sp.file_path, "rb") as fh:
            return fh.read()
    return b""


# ==============================================================================
# 1. OLE2 COMPOUND BINARY FILE (MS-CFB v3) + OLE PACKAGE STREAMS
# ==============================================================================
def _sanitize_filename_for_ole(filename: str) -> str:
    """Clean filename while preserving extension for Windows packager.dll."""
    base = os.path.basename(str(filename or "documento.bin").strip())
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).strip(" .")
    if not base:
        base = "documento.bin"
    return base[:180]


def _encode_ansi_safe(text: str) -> bytes:
    """Encode string as cp1252 (Windows ANSI), replacing unmappable chars safely."""
    try:
        return text.encode("cp1252")
    except UnicodeEncodeError:
        return text.encode("cp1252", errors="replace")


def build_ole_stream() -> bytes:
    """Builds the 20-byte \\x01Ole stream (MS-OLEDS 2.3.3)."""
    return struct.pack("<IIIII", 0x02000001, 0, 0, 0, 0)


def build_compobj_stream() -> bytes:
    """Builds the \\x01CompObj stream identifying an OLE Package object."""
    out = bytearray()
    # CompObjHeader (28 bytes)
    out += struct.pack("<III", 0xFFFE0001, 0x000A0003, 0xFFFFFFFF)
    out += CLSID_OLE_PACKAGE

    # AnsiUserType ("OLE Package")
    user_type = b"OLE Package\x00"
    out += struct.pack("<I", len(user_type)) + user_type

    # AnsiClipboardFormat (none)
    out += struct.pack("<I", 0)

    # Reserved1 / AnsiProgID ("Package")
    prog_id = b"Package\x00"
    out += struct.pack("<I", len(prog_id)) + prog_id

    # UnicodeMarker
    out += struct.pack("<I", 0x71B239F4)

    # UnicodeUserType ("OLE Package")
    u_user_type = "OLE Package\x00".encode("utf-16le")
    out += struct.pack("<I", len(u_user_type) // 2) + u_user_type

    # UnicodeClipboardFormat (none)
    out += struct.pack("<I", 0)

    # UnicodeProgID ("Package")
    u_prog_id = "Package\x00".encode("utf-16le")
    out += struct.pack("<I", len(u_prog_id) // 2) + u_prog_id

    return bytes(out)


def build_ole10native_stream(filename: str, file_data: bytes) -> bytes:
    """
    Builds the \\x01Ole10Native stream compatible with Windows packager.dll,
    Apache POI, LibreOffice, and oletools.
    """
    clean_name = _sanitize_filename_for_ole(filename)
    temp_path = f"C:\\Temp\\{clean_name}"

    label_ansi = _encode_ansi_safe(clean_name) + b"\x00"
    path_ansi = _encode_ansi_safe(temp_path) + b"\x00"

    payload = bytearray()
    # Flags1 = 0x0002
    payload += struct.pack("<H", 0x0002)
    # Label (NUL-terminated ANSI)
    payload += label_ansi
    # Source FileName (NUL-terminated ANSI)
    payload += path_ansi
    # Flags2 = 0x0000, Type = 0x0003 (embedded file)
    payload += struct.pack("<HH", 0x0000, 0x0003)
    # TempPath length (including NUL) + TempPath (NUL-terminated ANSI)
    payload += struct.pack("<I", len(path_ansi))
    payload += path_ansi
    # Actual file byte size + raw file bytes
    payload += struct.pack("<I", len(file_data))
    payload += file_data

    # Windows Vista/7/10/11 Unicode extension (preserves accents in Portuguese filenames)
    u_temp_path = temp_path.encode("utf-16le")
    u_label = clean_name.encode("utf-16le")
    payload += struct.pack("<I", len(temp_path)) + u_temp_path
    payload += struct.pack("<I", len(clean_name)) + u_label
    payload += struct.pack("<I", len(temp_path)) + u_temp_path

    # Prepend total payload size (uint32 LE)
    return struct.pack("<I", len(payload)) + bytes(payload)


def _pack_dir_entry(
    name: str,
    obj_type: int,
    color: int,
    left_id: int,
    right_id: int,
    child_id: int,
    clsid: bytes,
    start_sector: int,
    stream_size: int,
) -> bytes:
    """Packs a single 128-byte MS-CFB v3 Directory Entry."""
    name_utf16 = (name + "\x00").encode("utf-16le")
    if len(name_utf16) > 64:
        raise ValueError(f"CFB entry name too long: {name!r}")
    name_padded = name_utf16.ljust(64, b"\x00")
    name_byte_len = len(name_utf16)

    entry = bytearray()
    entry += name_padded                                         # 0x00 (64B)
    entry += struct.pack("<H", name_byte_len)                    # 0x40 (2B)
    entry += struct.pack("<BB", obj_type, color)                 # 0x42 (2B)
    entry += struct.pack("<III", left_id, right_id, child_id)    # 0x44 (12B)
    entry += clsid                                               # 0x50 (16B)
    entry += struct.pack("<I", 0)                                # 0x60 State bits (4B)
    entry += struct.pack("<QQ", 0, 0)                            # 0x64 Create/Modify time (16B)
    entry += struct.pack("<I", start_sector)                     # 0x74 Start sector (4B)
    entry += struct.pack("<Q", stream_size)                      # 0x78 Stream size (8B)
    assert len(entry) == 128
    return bytes(entry)


def _pad_to(data: bytes, block_size: int) -> bytes:
    rem = len(data) % block_size
    if rem == 0:
        return data
    return data + (b"\x00" * (block_size - rem))


def build_ole_package_bin(filename: str, file_data: bytes) -> bytes:
    """
    Constructs a complete, MS-CFB v3 compliant OLE2 Compound Binary File
    wrapping `file_data` as an OLE Package (\\x01Ole, \\x01CompObj, \\x01Ole10Native).

    Handles both small files (< 4096 bytes, stored in MiniStream) and large
    files (>= 4096 bytes, including multi-megabyte files requiring DIFAT sectors).
    """
    stream_ole = build_ole_stream()
    stream_compobj = build_compobj_stream()
    stream_native = build_ole10native_stream(filename, file_data)

    streams = [
        ("\x01Ole", stream_ole),
        ("\x01CompObj", stream_compobj),
        ("\x01Ole10Native", stream_native),
    ]

    # 1. Partition streams into MiniStream (< 4096B) vs Regular Sectors (>= 4096B)
    ministream_buf = bytearray()
    minifat_entries: List[int] = []

    regular_sectors: List[bytes] = []
    fat_entries: List[int] = []

    def alloc_regular_chain(raw: bytes) -> int:
        if not raw:
            return ENDOFCHAIN
        padded = _pad_to(raw, SECTOR_SIZE)
        n_sec = len(padded) // SECTOR_SIZE
        start = len(regular_sectors)
        for i in range(n_sec):
            regular_sectors.append(padded[i * SECTOR_SIZE:(i + 1) * SECTOR_SIZE])
            fat_entries.append(start + i + 1 if i < n_sec - 1 else ENDOFCHAIN)
        return start

    def alloc_mini_chain(raw: bytes) -> int:
        if not raw:
            return ENDOFCHAIN
        padded = _pad_to(raw, MINI_SECTOR_SIZE)
        n_mini = len(padded) // MINI_SECTOR_SIZE
        start = len(minifat_entries)
        ministream_buf.extend(padded)
        for i in range(n_mini):
            minifat_entries.append(start + i + 1 if i < n_mini - 1 else ENDOFCHAIN)
        return start

    stream_locations: Dict[str, Tuple[int, int]] = {}
    for s_name, s_bytes in streams:
        if len(s_bytes) < MINI_STREAM_CUTOFF:
            start_s = alloc_mini_chain(s_bytes)
        else:
            start_s = alloc_regular_chain(s_bytes)
        stream_locations[s_name] = (start_s, len(s_bytes))

    # 2. Allocate MiniStream container in regular sectors (pointed to by Root Entry)
    ministream_bytes = bytes(ministream_buf)
    ministream_start = alloc_regular_chain(ministream_bytes) if ministream_bytes else ENDOFCHAIN

    # 3. Allocate MiniFAT sectors (if any)
    minifat_start = ENDOFCHAIN
    num_minifat_sectors = 0
    if minifat_entries:
        # Pad MiniFAT to multiple of 128 entries (512 bytes) with FREESECT
        while len(minifat_entries) % 128 != 0:
            minifat_entries.append(FREESECT)
        minifat_bytes = struct.pack(f"<{len(minifat_entries)}I", *minifat_entries)
        num_minifat_sectors = len(minifat_bytes) // SECTOR_SIZE
        minifat_start = alloc_regular_chain(minifat_bytes)

    # 4. Build Directory Sector (4 entries: Root + 3 streams -> exactly 512 bytes)
    # MS-CFB sort order: len("\x01Ole")=4 < len("\x01CompObj")=8 < len("\x01Ole10Native")=12
    # Perfect Red-Black tree: Root.Child = 2 (\x01CompObj, Black), Left = 1 (\x01Ole, Red), Right = 3 (\x01Ole10Native, Red)
    dir_entry_0 = _pack_dir_entry(
        name="Root Entry",
        obj_type=0x05,
        color=0x01,
        left_id=NOSTREAM,
        right_id=NOSTREAM,
        child_id=2,
        clsid=CLSID_OLE_PACKAGE,
        start_sector=ministream_start,
        stream_size=len(ministream_bytes),
    )
    dir_entry_1 = _pack_dir_entry(
        name="\x01Ole",
        obj_type=0x02,
        color=0x00,
        left_id=NOSTREAM,
        right_id=NOSTREAM,
        child_id=NOSTREAM,
        clsid=b"\x00" * 16,
        start_sector=stream_locations["\x01Ole"][0],
        stream_size=stream_locations["\x01Ole"][1],
    )
    dir_entry_2 = _pack_dir_entry(
        name="\x01CompObj",
        obj_type=0x02,
        color=0x01,
        left_id=1,
        right_id=3,
        child_id=NOSTREAM,
        clsid=b"\x00" * 16,
        start_sector=stream_locations["\x01CompObj"][0],
        stream_size=stream_locations["\x01CompObj"][1],
    )
    dir_entry_3 = _pack_dir_entry(
        name="\x01Ole10Native",
        obj_type=0x02,
        color=0x00,
        left_id=NOSTREAM,
        right_id=NOSTREAM,
        child_id=NOSTREAM,
        clsid=b"\x00" * 16,
        start_sector=stream_locations["\x01Ole10Native"][0],
        stream_size=stream_locations["\x01Ole10Native"][1],
    )
    dir_sector_bytes = dir_entry_0 + dir_entry_1 + dir_entry_2 + dir_entry_3
    assert len(dir_sector_bytes) == SECTOR_SIZE
    dir_start_sector = alloc_regular_chain(dir_sector_bytes)

    # 5. Compute required FAT and DIFAT sector counts iteratively until stable
    data_sector_count = len(regular_sectors)
    num_fat_sectors = 1
    num_difat_sectors = 0
    while True:
        total_sectors = data_sector_count + num_fat_sectors + num_difat_sectors
        needed_fat = max(1, math.ceil(total_sectors / 128))
        needed_difat = 0 if needed_fat <= 109 else math.ceil((needed_fat - 109) / 127)
        if needed_fat == num_fat_sectors and needed_difat == num_difat_sectors:
            break
        num_fat_sectors = needed_fat
        num_difat_sectors = needed_difat

    # 6. Assign sector IDs for DIFAT sectors (if any) and FAT sectors
    difat_sector_ids: List[int] = []
    difat_start_sector = ENDOFCHAIN
    if num_difat_sectors > 0:
        difat_start_sector = len(fat_entries)
        for _ in range(num_difat_sectors):
            difat_sector_ids.append(len(fat_entries))
            fat_entries.append(DIFSECT)

    fat_sector_ids: List[int] = []
    for _ in range(num_fat_sectors):
        fat_sector_ids.append(len(fat_entries))
        fat_entries.append(FATSECT)

    # Pad FAT to exact multiple of 128 uint32 entries
    while len(fat_entries) < num_fat_sectors * 128:
        fat_entries.append(FREESECT)

    # Build DIFAT sector binary blocks
    difat_sector_blocks: List[bytes] = []
    if num_difat_sectors > 0:
        extra_fat_ids = fat_sector_ids[109:]
        for idx_d in range(num_difat_sectors):
            chunk = extra_fat_ids[idx_d * 127:(idx_d + 1) * 127]
            while len(chunk) < 127:
                chunk.append(FREESECT)
            next_difat = difat_sector_ids[idx_d + 1] if idx_d < num_difat_sectors - 1 else ENDOFCHAIN
            chunk.append(next_difat)
            difat_sector_blocks.append(struct.pack("<128I", *chunk))

    # Build FAT sector binary blocks
    fat_sector_blocks: List[bytes] = []
    for i in range(num_fat_sectors):
        chunk = fat_entries[i * 128:(i + 1) * 128]
        fat_sector_blocks.append(struct.pack("<128I", *chunk))

    # 7. Build 512-byte CFB Header
    header_difat = fat_sector_ids[:109]
    while len(header_difat) < 109:
        header_difat.append(FREESECT)

    header = bytearray()
    header += CFB_MAGIC                                          # 0x00 (8B)
    header += b"\x00" * 16                                       # 0x08 Header CLSID (16B)
    header += struct.pack("<HHHHH", 0x003E, 0x0003, 0xFFFE, 9, 6)  # 0x18 (10B)
    header += b"\x00" * 6                                        # 0x22 Reserved (6B)
    header += struct.pack(
        "<IIIIIIII",
        0,                         # 0x28 Number of Directory Sectors (0 for v3)
        num_fat_sectors,           # 0x2C Number of FAT Sectors
        dir_start_sector,          # 0x30 First Directory Sector
        0,                         # 0x34 Transaction Signature
        MINI_STREAM_CUTOFF,        # 0x38 Mini Stream Cutoff Size (4096)
        minifat_start,             # 0x3C First Mini FAT Sector
        num_minifat_sectors,       # 0x40 Number of Mini FAT Sectors
        difat_start_sector,        # 0x44 First DIFAT Sector
    )
    header += struct.pack("<I", num_difat_sectors)               # 0x48 Number of DIFAT Sectors
    header += struct.pack("<109I", *header_difat)                # 0x4C DIFAT[0..108] (436B)
    assert len(header) == SECTOR_SIZE

    return b"".join([bytes(header)] + regular_sectors + difat_sector_blocks + fat_sector_blocks)


# ==============================================================================
# 2. CRISP EXCEL-STYLE OLE ICON RENDERER (PNG)
# ==============================================================================
def _load_font(size: int, bold: bool = False):
    """Loads a clean TrueType font if available (Windows/Linux), falling back to PIL default."""
    candidates = []
    if bold:
        candidates = [
            "C:/Windows/Fonts/calibrib.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "C:/Windows/Fonts/segoeuib.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ]
    else:
        candidates = [
            "C:/Windows/Fonts/calibri.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "C:/Windows/Fonts/segoeui.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        ]
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _wrap_filename_lines(filename: str, max_chars_per_line: int = 16, max_lines: int = 2) -> List[str]:
    """Wraps a filename neatly across up to 2 lines, keeping the extension visible."""
    text = str(filename or "documento").strip()
    if len(text) <= max_chars_per_line:
        return [text]

    lines: List[str] = []
    rem = text
    while rem and len(lines) < max_lines:
        if len(rem) <= max_chars_per_line:
            lines.append(rem)
            rem = ""
            break
        if len(lines) == max_lines - 1:
            # Last line: preserve extension if possible
            _, ext = os.path.splitext(rem)
            if ext and len(ext) <= 6 and max_chars_per_line > len(ext) + 2:
                keep = max_chars_per_line - len(ext) - 1
                lines.append(rem[:keep] + "…" + ext)
            else:
                lines.append(rem[: max_chars_per_line - 1] + "…")
            break
        # Break cleanly
        lines.append(rem[:max_chars_per_line])
        rem = rem[max_chars_per_line:]
    return lines


def _icon_theme_for_ext(ext: str) -> Tuple[str, Tuple[int, int, int], Tuple[int, int, int]]:
    """Returns (badge_label, primary_rgb, light_bg_rgb) for a file extension."""
    e = ext.lower().lstrip(".")
    if e == "pdf":
        return ("PDF", (220, 38, 38), (254, 242, 242))
    if e in ("xlsx", "xls", "xlsm", "csv"):
        return ("XLS", (22, 163, 74), (240, 253, 244))
    if e in ("docx", "doc", "rtf"):
        return ("DOC", (37, 99, 235), (239, 246, 255))
    if e in ("png", "jpg", "jpeg", "gif", "webp", "bmp"):
        return ("IMG", (124, 58, 237), (245, 243, 255))
    if e in ("xml", "ofx", "json"):
        return (e.upper()[:4], (217, 119, 6), (255, 251, 235))
    if e in ("zip", "rar", "7z"):
        return ("ZIP", (180, 83, 9), (254, 243, 199))
    if e == "txt":
        return ("TXT", (71, 85, 105), (248, 250, 252))
    label = (e.upper()[:4] if e else "ARQ")
    return (label, (51, 65, 85), (241, 245, 249))


def render_ole_icon_png(filename: str, width: int = 116, height: int = 96) -> bytes:
    """
    Renders a crisp, Excel-native-looking square icon PNG (white card with dark
    border, file-type document icon at top, wrapped filename underneath).
    """
    if not HAS_PIL:
        # Minimal valid 1x1 white PNG fallback
        return base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4//8/AAX+Av4N70a4AAAAAElFTkSuQmCC"
        )

    # Render at 2x supersampling for crisp anti-aliased lines and text
    scale = 2
    W, H = width * scale, height * scale
    img = Image.new("RGB", (W, H), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    _, ext = os.path.splitext(filename)
    badge_text, color_main, color_soft = _icon_theme_for_ext(ext)

    # Outer crisp border (matching Excel OLE icon box)
    draw.rectangle([0, 0, W - 1, H - 1], fill=(255, 255, 255), outline=(30, 41, 59), width=2)

    # Document sheet icon centered in upper half
    doc_w = 60
    doc_h = 74
    dx0 = (W - doc_w) // 2
    dy0 = 16
    dx1 = dx0 + doc_w
    dy1 = dy0 + doc_h
    fold = 16

    # Page body with folded top-right corner
    page_poly = [
        (dx0, dy0),
        (dx1 - fold, dy0),
        (dx1, dy0 + fold),
        (dx1, dy1),
        (dx0, dy1),
    ]
    draw.polygon(page_poly, fill=color_soft, outline=color_main)
    draw.line(page_poly + [page_poly[0]], fill=color_main, width=4)

    # Folded corner triangle
    fold_poly = [(dx1 - fold, dy0), (dx1 - fold, dy0 + fold), (dx1, dy0 + fold)]
    draw.polygon(fold_poly, fill=(255, 255, 255), outline=color_main)
    draw.line(fold_poly + [fold_poly[0]], fill=color_main, width=3)

    # Subtle decorative content lines inside the icon page
    line_y = dy0 + 24
    draw.line([(dx0 + 12, line_y), (dx1 - 14, line_y)], fill=color_main, width=3)
    draw.line([(dx0 + 12, line_y + 10), (dx1 - 18, line_y + 10)], fill=color_main, width=3)

    # Colored extension badge bar across bottom of document icon
    badge_y0 = dy1 - 28
    badge_y1 = dy1 - 6
    draw.rounded_rectangle(
        [dx0 - 6, badge_y0, dx1 + 6, badge_y1],
        radius=5,
        fill=color_main,
    )
    font_badge = _load_font(17, bold=True)
    bbox_b = draw.textbbox((0, 0), badge_text, font=font_badge)
    bw = bbox_b[2] - bbox_b[0]
    bh = bbox_b[3] - bbox_b[1]
    draw.text(
        ((W - bw) // 2, badge_y0 + (badge_y1 - badge_y0 - bh) // 2 - 2),
        badge_text,
        fill=(255, 255, 255),
        font=font_badge,
    )

    # Filename wrapped below icon (up to 2 lines, centered)
    clean_label = _sanitize_filename_for_ole(filename)
    lines = _wrap_filename_lines(clean_label, max_chars_per_line=17, max_lines=2)
    font_label = _load_font(20, bold=False)

    y_text = dy1 + 14
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font_label)
        tw = bbox[2] - bbox[0]
        draw.text(((W - tw) // 2, y_text), line, fill=(15, 23, 42), font=font_label)
        y_text += 26

    # Downsample smoothly to target size
    img_final = img.resize((width, height), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img_final.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


# ==============================================================================
# 3. OOXML .XLSX POST-PROCESSOR (INJECTS OLE OBJECTS, VML, IMAGES, RELS)
# ==============================================================================
# Default column widths (in pixels) for our Ficha sheet:
# Col A=4(33px), B=22(159px), C=46(327px), D=20(145px), E=20(145px)
DEFAULT_FICHA_COL_PX = {
    0: 33,
    1: 159,
    2: 327,
    3: 145,
    4: 145,
    5: 64,
}


def _px_to_col_and_offset(
    start_col: int,
    offset_px: int,
    col_widths_px: Dict[int, int],
) -> Tuple[int, int]:
    """Converts a horizontal pixel offset from `start_col` into (col_idx, px_within_col)."""
    col = start_col
    rem = max(0, offset_px)
    while True:
        w = col_widths_px.get(col, 64)
        if rem < w:
            return (col, rem)
        rem -= w
        col += 1


def _next_rid(rels_root: etree._Element) -> str:
    max_id = 0
    for rel in rels_root:
        rid = rel.get("Id", "")
        m = re.match(r"^rId(\d+)$", rid)
        if m:
            max_id = max(max_id, int(m.group(1)))
    return f"rId{max_id + 1}"


def _ensure_content_type_defaults(ct_bytes: bytes) -> bytes:
    """Ensures .bin, .vml, and .png Default entries exist in [Content_Types].xml."""
    root = etree.fromstring(ct_bytes)
    existing_exts = {
        (el.get("Extension") or "").lower()
        for el in root.findall(f"{{{NS_CT}}}Default")
    }
    required = [
        ("bin", "application/vnd.openxmlformats-officedocument.oleObject"),
        ("vml", "application/vnd.openxmlformats-officedocument.vmlDrawing"),
        ("png", "image/png"),
    ]
    insert_pos = 0
    for idx, child in enumerate(root):
        if child.tag == f"{{{NS_CT}}}Default":
            insert_pos = idx + 1

    for ext, ctype in required:
        if ext not in existing_exts:
            el = etree.Element(f"{{{NS_CT}}}Default", Extension=ext, ContentType=ctype)
            root.insert(insert_pos, el)
            insert_pos += 1

    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _build_vml_drawing(
    drawing_num: int,
    shapes_meta: List[Dict],
) -> Tuple[bytes, bytes]:
    """
    Generates `xl/drawings/vmlDrawing{drawing_num}.vml` and its `.rels` file.
    """
    shape_blocks: List[str] = []
    rels_root = etree.Element(f"{{{NS_PKG_REL}}}Relationships")

    for idx, sm in enumerate(shapes_meta, start=1):
        rid = f"rId{idx}"
        etree.SubElement(
            rels_root,
            f"{{{NS_PKG_REL}}}Relationship",
            Id=rid,
            Type=REL_TYPE_IMG,
            Target=f"../media/{sm['image_name']}",
        )
        anchor_csv = (
            f"{sm['from_col']}, {sm['from_col_off_px']}, "
            f"{sm['from_row']}, {sm['from_row_off_px']}, "
            f"{sm['to_col']}, {sm['to_col_off_px']}, "
            f"{sm['to_row']}, {sm['to_row_off_px']}"
        )
        # Approximate pt positioning for style attribute (Excel uses Anchor primarily)
        margin_left_pt = sm["margin_left_pt"]
        margin_top_pt = sm["margin_top_pt"]
        width_pt = sm["width_pt"]
        height_pt = sm["height_pt"]
        shape_id = sm["shape_id"]

        shape_blocks.append(
            f' <v:shape id="_x0000_s{shape_id}" type="#_x0000_t75"\n'
            f'  style="position:absolute;margin-left:{margin_left_pt:.1f}pt;'
            f'margin-top:{margin_top_pt:.1f}pt;width:{width_pt:.1f}pt;'
            f'height:{height_pt:.1f}pt;z-index:{idx}"\n'
            f'  filled="t" fillcolor="window [65]" stroked="t" strokecolor="windowText [64]"\n'
            f'  o:insetmode="auto">\n'
            f'  <v:fill color2="window [65]"/>\n'
            f'  <v:imagedata o:relid="{rid}" o:title=""/>\n'
            f'  <x:ClientData ObjectType="Pict">\n'
            f'   <x:SizeWithCells/>\n'
            f'   <x:Anchor>{anchor_csv}</x:Anchor>\n'
            f'   <x:CF>Pict</x:CF>\n'
            f'   <x:AutoPict/>\n'
            f'  </x:ClientData>\n'
            f' </v:shape>'
        )

    vml_xml = (
        '<xml xmlns:v="urn:schemas-microsoft-com:vml"\n'
        ' xmlns:o="urn:schemas-microsoft-com:office:office"\n'
        ' xmlns:x="urn:schemas-microsoft-com:office:excel">\n'
        ' <o:shapelayout v:ext="edit">\n'
        f'  <o:idmap v:ext="edit" data="{drawing_num}"/>\n'
        ' </o:shapelayout>\n'
        ' <v:shapetype id="_x0000_t75" coordsize="21600,21600" o:spt="75"\n'
        '  o:preferrelative="t" path="m@4@5l@4@11@9@11@9@5xe" filled="f" stroked="f">\n'
        '  <v:stroke joinstyle="miter"/>\n'
        '  <v:formulas>\n'
        '   <v:f eqn="if lineDrawn pixelLineWidth 0"/>\n'
        '   <v:f eqn="sum @0 1 0"/>\n'
        '   <v:f eqn="sum 0 0 @1"/>\n'
        '   <v:f eqn="prod @2 1 2"/>\n'
        '   <v:f eqn="prod @3 21600 pixelWidth"/>\n'
        '   <v:f eqn="prod @3 21600 pixelHeight"/>\n'
        '   <v:f eqn="sum @0 0 1"/>\n'
        '   <v:f eqn="prod @6 1 2"/>\n'
        '   <v:f eqn="prod @7 21600 pixelWidth"/>\n'
        '   <v:f eqn="sum @8 21600 0"/>\n'
        '   <v:f eqn="prod @7 21600 pixelHeight"/>\n'
        '   <v:f eqn="sum @10 21600 0"/>\n'
        '  </v:formulas>\n'
        '  <v:path o:extrusionok="f" gradientshapeok="t" o:connecttype="rect"/>\n'
        '  <o:lock v:ext="edit" aspectratio="t"/>\n'
        ' </v:shapetype>\n'
        + "\n".join(shape_blocks)
        + "\n</xml>\n"
    ).encode("utf-8")

    rels_bytes = etree.tostring(
        rels_root, xml_declaration=True, encoding="UTF-8", standalone=True
    )
    return vml_xml, rels_bytes


# ECMA-376 CT_Worksheet child element order (elements that must appear AFTER legacyDrawing / oleObjects)
_AFTER_LEGACY_DRAWING = {
    "legacyDrawingHF", "drawingHF", "picture", "oleObjects",
    "controls", "webPublishItems", "tableParts", "extLst",
}
_AFTER_OLE_OBJECTS = {
    "controls", "webPublishItems", "tableParts", "extLst",
}


def _insert_in_schema_order(ws_root: etree._Element, elem: etree._Element, after_tags: set) -> None:
    """Inserts `elem` right before the first child whose localname is in `after_tags`."""
    for idx, child in enumerate(ws_root):
        local = etree.QName(child.tag).localname
        if local in after_tags:
            ws_root.insert(idx, elem)
            return
    ws_root.append(elem)


def _inject_sheet_ole_xml(
    sheet_xml_bytes: bytes,
    vml_rid: str,
    shapes_meta: List[Dict],
) -> bytes:
    """
    Updates a worksheet XML part with `<legacyDrawing>` and `<oleObjects>`
    strictly conforming to ECMA-376 CT_Worksheet element ordering.
    """
    parser = etree.XMLParser(remove_blank_text=False)
    old_root = etree.fromstring(sheet_xml_bytes, parser=parser)

    # Ensure required namespaces are declared on <worksheet>
    nsmap = dict(old_root.nsmap)
    nsmap.setdefault(None, NS_MAIN)
    nsmap.setdefault("r", NS_REL)
    nsmap.setdefault("mc", NS_MC)
    nsmap.setdefault("x14", NS_X14)
    nsmap.setdefault("xdr", NS_XDR)

    new_root = etree.Element(old_root.tag, attrib=dict(old_root.attrib), nsmap=nsmap)
    for child in list(old_root):
        new_root.append(child)

    # 1. Add <legacyDrawing r:id="..."/> in exact schema position
    legacy_el = etree.Element(f"{{{NS_MAIN}}}legacyDrawing")
    legacy_el.set(f"{{{NS_REL}}}id", vml_rid)
    _insert_in_schema_order(new_root, legacy_el, _AFTER_LEGACY_DRAWING)

    # 2. Build <oleObjects> container with one <mc:AlternateContent> per OLE object
    ole_objects_el = etree.Element(f"{{{NS_MAIN}}}oleObjects")
    for sm in shapes_meta:
        alt_el = etree.SubElement(ole_objects_el, f"{{{NS_MC}}}AlternateContent")

        # x14 Choice (Excel 2010–365)
        choice_el = etree.SubElement(alt_el, f"{{{NS_MC}}}Choice", Requires="x14")
        ole_c = etree.SubElement(
            choice_el,
            f"{{{NS_MAIN}}}oleObject",
            progId="Package",
            dvAspect="DVASPECT_ICON",
            shapeId=str(sm["shape_id"]),
        )
        ole_c.set(f"{{{NS_REL}}}id", sm["ole_rid"])

        obj_pr = etree.SubElement(ole_c, f"{{{NS_MAIN}}}objectPr", defaultSize="0")
        obj_pr.set(f"{{{NS_REL}}}id", sm["img_rid"])

        anchor = etree.SubElement(obj_pr, f"{{{NS_MAIN}}}anchor", moveWithCells="1")
        frm = etree.SubElement(anchor, f"{{{NS_MAIN}}}from")
        etree.SubElement(frm, f"{{{NS_XDR}}}col").text = str(sm["from_col"])
        etree.SubElement(frm, f"{{{NS_XDR}}}colOff").text = str(sm["from_col_off_px"] * EMU_PER_PX)
        etree.SubElement(frm, f"{{{NS_XDR}}}row").text = str(sm["from_row"])
        etree.SubElement(frm, f"{{{NS_XDR}}}rowOff").text = str(sm["from_row_off_px"] * EMU_PER_PX)

        to = etree.SubElement(anchor, f"{{{NS_MAIN}}}to")
        etree.SubElement(to, f"{{{NS_XDR}}}col").text = str(sm["to_col"])
        etree.SubElement(to, f"{{{NS_XDR}}}colOff").text = str(sm["to_col_off_px"] * EMU_PER_PX)
        etree.SubElement(to, f"{{{NS_XDR}}}row").text = str(sm["to_row"])
        etree.SubElement(to, f"{{{NS_XDR}}}rowOff").text = str(sm["to_row_off_px"] * EMU_PER_PX)

        # Fallback (Excel 2007)
        fb_el = etree.SubElement(alt_el, f"{{{NS_MC}}}Fallback")
        ole_fb = etree.SubElement(
            fb_el,
            f"{{{NS_MAIN}}}oleObject",
            progId="Package",
            dvAspect="DVASPECT_ICON",
            shapeId=str(sm["shape_id"]),
        )
        ole_fb.set(f"{{{NS_REL}}}id", sm["ole_rid"])

    _insert_in_schema_order(new_root, ole_objects_el, _AFTER_OLE_OBJECTS)

    return etree.tostring(new_root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _resolve_sheet_targets(zf: zipfile.ZipFile) -> Dict[str, str]:
    """Maps worksheet display name -> ZIP archive path (e.g. '10001' -> 'xl/worksheets/sheet4.xml')."""
    wb_root = etree.fromstring(zf.read("xl/workbook.xml"))
    wb_rels_root = etree.fromstring(zf.read("xl/_rels/workbook.xml.rels"))

    rid_to_target: Dict[str, str] = {}
    for rel in wb_rels_root:
        rid = rel.get("Id")
        target = rel.get("Target", "")
        if rid and target:
            norm = target.lstrip("/")
            if not norm.startswith("xl/"):
                norm = f"xl/{norm}"
            rid_to_target[rid] = norm

    sheet_map: Dict[str, str] = {}
    sheets_node = wb_root.find(f"{{{NS_MAIN}}}sheets")
    if sheets_node is not None:
        for sh in sheets_node.findall(f"{{{NS_MAIN}}}sheet"):
            name = sh.get("name")
            rid = sh.get(f"{{{NS_REL}}}id")
            if name and rid and rid in rid_to_target:
                sheet_map[name] = rid_to_target[rid]
    return sheet_map


def decode_base64_payload(raw_b64: str) -> Optional[bytes]:
    """Safely decodes a plain base64 string or data URL ('data:...;base64,...')."""
    if not raw_b64 or not isinstance(raw_b64, str):
        return None
    s = raw_b64.strip()
    if not s:
        return None
    if "," in s and s[:60].lower().startswith("data:"):
        s = s.split(",", 1)[1].strip()
    try:
        return base64.b64decode(s)
    except Exception:
        return None


def embed_ole_objects_in_xlsx(
    xlsx_path: str,
    specs: List[EmbeddedDocumentSpec],
    col_widths_px: Optional[Dict[int, int]] = None,
) -> int:
    """
    Post-processes an existing `.xlsx` file in-place to embed all `specs` as
    native Microsoft Excel OLE Package Objects with crisp file-type square icons.

    Returns the number of embedded OLE objects written.
    """
    if not specs:
        return 0

    widths = col_widths_px or DEFAULT_FICHA_COL_PX

    # Group specs by sheet name
    by_sheet: Dict[str, List[EmbeddedDocumentSpec]] = {}
    for sp in specs:
        if _spec_has_content(sp):
            by_sheet.setdefault(sp.sheet_name, []).append(sp)

    if not by_sheet:
        return 0

    with zipfile.ZipFile(xlsx_path, "r") as zin:
        sheet_targets = _resolve_sheet_targets(zin)
        existing_entries = {info.filename: zin.read(info.filename) for info in zin.infolist()}

    new_entries: Dict[str, bytes] = dict(existing_entries)
    ole_counter = 0
    img_counter = 0
    vml_counter = 0
    embedded_total = 0

    icon_w_px = 112
    icon_h_px = 94
    gap_x_px = 12
    pad_left_px = 10
    pad_top_px = 8
    row_height_px = 27  # 20pt ≈ 26.67px

    ole_write_queue: List[Tuple[str, EmbeddedDocumentSpec]] = []

    for sheet_name, sheet_specs in by_sheet.items():
        sheet_xml_path = sheet_targets.get(sheet_name)
        if not sheet_xml_path or sheet_xml_path not in new_entries:
            continue

        vml_counter += 1
        vml_name = f"vmlDrawing{vml_counter}.vml"
        vml_zip_path = f"xl/drawings/{vml_name}"
        vml_rels_zip_path = f"xl/drawings/_rels/{vml_name}.rels"

        # Load or create sheet .rels
        sheet_basename = os.path.basename(sheet_xml_path)
        sheet_rels_path = f"xl/worksheets/_rels/{sheet_basename}.rels"
        if sheet_rels_path in new_entries:
            sheet_rels_root = etree.fromstring(new_entries[sheet_rels_path])
        else:
            sheet_rels_root = etree.Element(f"{{{NS_PKG_REL}}}Relationships")

        # Add relationship to vmlDrawing
        vml_rid = _next_rid(sheet_rels_root)
        etree.SubElement(
            sheet_rels_root,
            f"{{{NS_PKG_REL}}}Relationship",
            Id=vml_rid,
            Type=REL_TYPE_VML,
            Target=f"../drawings/{vml_name}",
        )

        shapes_meta: List[Dict] = []

        for idx_in_sheet, sp in enumerate(sheet_specs):
            ole_counter += 1
            img_counter += 1
            embedded_total += 1

            ole_filename = f"oleObject{ole_counter}.bin"
            img_filename = f"image{img_counter}.png"

            # 1. Queue MS-CFB OLE Package binary (streamed directly to zip to keep RAM low) and build icon PNG
            ole_write_queue.append((f"xl/embeddings/{ole_filename}", sp))
            img_bytes = render_ole_icon_png(sp.filename, width=icon_w_px, height=icon_h_px)

            new_entries[f"xl/media/{img_filename}"] = img_bytes

            # 2. Register relationships on the worksheet
            ole_rid = _next_rid(sheet_rels_root)
            etree.SubElement(
                sheet_rels_root,
                f"{{{NS_PKG_REL}}}Relationship",
                Id=ole_rid,
                Type=REL_TYPE_OLE,
                Target=f"../embeddings/{ole_filename}",
            )
            img_rid = _next_rid(sheet_rels_root)
            etree.SubElement(
                sheet_rels_root,
                f"{{{NS_PKG_REL}}}Relationship",
                Id=img_rid,
                Type=REL_TYPE_IMG,
                Target=f"../media/{img_filename}",
            )

            # 3. Compute clean non-overlapping grid placement inside the drop zone
            slot = sp.slot_index if sp.slot_index >= 0 else idx_in_sheet
            grid_col_idx = slot % sp.max_per_row
            grid_row_idx = slot // sp.max_per_row

            x0_px = pad_left_px + grid_col_idx * (icon_w_px + gap_x_px)
            x1_px = x0_px + icon_w_px
            from_col, from_col_off_px = _px_to_col_and_offset(sp.start_col_0, x0_px, widths)
            to_col, to_col_off_px = _px_to_col_and_offset(sp.start_col_0, x1_px, widths)

            # Each icon row occupies 4 Excel rows (~108px) cleanly
            base_row = sp.start_row_0 + grid_row_idx * 4
            from_row = base_row
            from_row_off_px = pad_top_px
            total_y_px = pad_top_px + icon_h_px
            row_span = total_y_px // row_height_px
            to_row = base_row + row_span
            to_row_off_px = total_y_px % row_height_px

            shape_id = 1024 * vml_counter + (idx_in_sheet + 1)

            # Approximate pt values for VML style
            left_cols_px = sum(widths.get(c, 64) for c in range(sp.start_col_0))
            margin_left_pt = (left_cols_px + x0_px) * 0.75
            margin_top_pt = (base_row * 19.0) + (pad_top_px * 0.75)

            shapes_meta.append({
                "shape_id": shape_id,
                "ole_rid": ole_rid,
                "img_rid": img_rid,
                "image_name": img_filename,
                "from_col": from_col,
                "from_col_off_px": from_col_off_px,
                "from_row": from_row,
                "from_row_off_px": from_row_off_px,
                "to_col": to_col,
                "to_col_off_px": to_col_off_px,
                "to_row": to_row,
                "to_row_off_px": to_row_off_px,
                "margin_left_pt": margin_left_pt,
                "margin_top_pt": margin_top_pt,
                "width_pt": icon_w_px * 0.75,
                "height_pt": icon_h_px * 0.75,
            })

        # 4. Write VML drawing + VML rels + updated sheet XML + updated sheet rels
        vml_bytes, vml_rels_bytes = _build_vml_drawing(vml_counter, shapes_meta)
        new_entries[vml_zip_path] = vml_bytes
        new_entries[vml_rels_zip_path] = vml_rels_bytes
        new_entries[sheet_rels_path] = etree.tostring(
            sheet_rels_root, xml_declaration=True, encoding="UTF-8", standalone=True
        )
        new_entries[sheet_xml_path] = _inject_sheet_ole_xml(
            new_entries[sheet_xml_path], vml_rid, shapes_meta
        )

    if embedded_total == 0:
        return 0

    # 5. Update [Content_Types].xml
    new_entries["[Content_Types].xml"] = _ensure_content_type_defaults(
        new_entries["[Content_Types].xml"]
    )

    # 6. Repackage .xlsx atomically via temporary file
    tmp_path = f"{xlsx_path}.ole_tmp"
    try:
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zout:
            for arcname, content in new_entries.items():
                zout.writestr(arcname, content)
            for arcname, sp in ole_write_queue:
                raw_data = _read_spec_bytes(sp)
                if raw_data:
                    ole_bytes = build_ole_package_bin(sp.filename, raw_data)
                    zout.writestr(arcname, ole_bytes)
        os.replace(tmp_path, xlsx_path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass

    return embedded_total
