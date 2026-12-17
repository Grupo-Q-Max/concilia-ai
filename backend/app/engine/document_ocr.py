"""Local OCR for accounting files, with coordinates for tabular review."""

import ctypes
import gc
import io
import re
import time
import zipfile
from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path
from threading import Lock

from pdfplumber.utils import extract_words
from pydantic import BaseModel, Field, ValidationError


IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff"}
IMAGE_WORKBOOKS = {".xlsx", ".xlsm"}
MAX_SCAN_PAGES = 50
MAX_REVIEW_PAGES = 100
MAX_PIXELS = 8_000_000
MAX_IMAGE_PIXELS = 40_000_000
_DATE = re.compile(r"^\s*\d{1,2}[/.-]\d{1,2}")
_AMOUNT = re.compile(r"\d+[.,]\d{2}(?!\d)")
_OCR_LOCK = Lock()
_engine = None
_engine_last_used_at: float = 0.0


def _trim_process_memory() -> None:
    """Devuelve páginas livres do heap glibc para o SO em containers Linux (Azure App Service)."""
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        pass


def release_idle_ocr_engine(idle_seconds: float = 600.0) -> bool:
    """Descarrega o motor ONNX/RapidOCR após inatividade para liberar ~400-600 MB de RAM no Azure."""
    global _engine, _engine_last_used_at
    if _engine is None:
        return False
    if (time.monotonic() - _engine_last_used_at) < idle_seconds:
        return False
    if not _OCR_LOCK.acquire(blocking=False):
        return False
    try:
        if _engine is None or (time.monotonic() - _engine_last_used_at) < idle_seconds:
            return False
        _engine = None
        _engine_last_used_at = 0.0
    finally:
        _OCR_LOCK.release()
    _trim_process_memory()
    return True


class DocumentOcrError(ValueError):
    pass


class ReviewCell(BaseModel):
    text: str = Field(max_length=4000)
    x0: float = Field(ge=0, le=25000)
    x1: float = Field(ge=0, le=25000)
    confidence: float | None = Field(default=None, ge=0, le=1)


class ReviewPage(BaseModel):
    label: str = Field(max_length=120)
    scanned: bool
    rows: list[list[ReviewCell]] = Field(max_length=5000)


class DocumentReview(BaseModel):
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    pages: list[ReviewPage] = Field(min_length=1, max_length=MAX_REVIEW_PAGES)


@dataclass
class DocumentPage:
    label: str
    lines: list[dict]
    scanned: bool = False


class ReviewRequired(ValueError):
    def __init__(self, review: DocumentReview, balance_check: dict | None = None):
        super().__init__("Confira a leitura das imagens antes de continuar.")
        self.review = review
        self.balance_check = balance_check

    def detail(self) -> dict:
        return {
            "code": "scan_review_required",
            "message": str(self),
            "review": self.review.model_dump(mode="json"),
            "balance_check": self.balance_check,
        }


def _fingerprint(path) -> str:
    with open(path, "rb") as source:
        return file_digest(source, "sha256").hexdigest()


def line_words(line: dict, x_tolerance: float = 3) -> list[dict]:
    if "words" in line:
        return line["words"]
    return extract_words(line["chars"], x_tolerance=x_tolerance)


def _cell_line(cells: list[dict]) -> dict:
    cells = sorted((cell for cell in cells if cell["text"].strip()), key=lambda cell: cell["x0"])
    words = []
    for cell in cells:
        text = cell["text"].strip()
        width = (cell["x1"] - cell["x0"]) / len(text)
        for word in re.finditer(r"\S+", text):
            words.append({
                "text": word[0],
                "x0": cell["x0"] + width * word.start(),
                "x1": cell["x0"] + width * word.end(),
            })
    return {"text": " ".join(cell["text"].strip() for cell in cells), "words": words, "cells": cells}


def review_pages(path, payload: str) -> list[DocumentPage]:
    if len(payload.encode("utf-8")) > 6 * 1024 * 1024:
        raise DocumentOcrError("A revisão é muito extensa. Divida o documento em arquivos menores.")
    try:
        review = DocumentReview.model_validate_json(payload)
        if any(len(row) > 250 or any(cell.x1 < cell.x0 for cell in row)
               for page in review.pages for row in page.rows):
            raise ValueError("Célula fora dos limites")
    except (ValidationError, ValueError) as exc:
        raise DocumentOcrError("A revisão é inválida. Faça uma nova leitura do arquivo.") from exc
    if review.fingerprint != _fingerprint(path):
        raise DocumentOcrError("O arquivo mudou desde a revisão. Faça uma nova leitura.")
    return [
        DocumentPage(page.label, [line for row in page.rows if (line := _cell_line(
            [cell.model_dump() for cell in row]))["text"]], scanned=page.scanned)
        for page in review.pages
    ]


def make_review(path, pages: list[DocumentPage]) -> DocumentReview:
    if len(pages) > MAX_REVIEW_PAGES:
        raise DocumentOcrError(f"Divida o documento em arquivos de até {MAX_REVIEW_PAGES} páginas para revisar a leitura.")
    return DocumentReview(fingerprint=_fingerprint(path), pages=[
        ReviewPage(label=page.label, scanned=page.scanned, rows=[
            [ReviewCell.model_validate(cell) for cell in line["cells"]]
            if "cells" in line
            else [ReviewCell(text=line["text"].strip(), x0=0, x1=0)]
            if "chars" not in line
            else [ReviewCell.model_validate(word) for word in line_words(line, x_tolerance=1.3)]
            for line in page.lines if line["text"].strip()
        ])
        for page in pages
    ])


def _recognize(image, scale: float = 1) -> list[dict]:
    global _engine, _engine_last_used_at
    try:
        import numpy as np
        from rapidocr import RapidOCR

        if _engine is None:
            _engine = RapidOCR(params={
                "Global.log_level": "warning",
                "Global.max_side_len": 1600,
                "Global.text_score": 0.35,
                "Global.use_cls": False,
                "EngineConfig.onnxruntime.intra_op_num_threads": 1,
                "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            })
        _engine_last_used_at = time.monotonic()
        result = _engine(np.asarray(image.convert("RGB"))[:, :, ::-1].copy())
        _engine_last_used_at = time.monotonic()
    except Exception as exc:
        raise DocumentOcrError("O leitor de imagens não está disponível para processar este arquivo.") from exc
    if result.boxes is None:
        return []

    boxes = []
    for points, text, score in zip(result.boxes, result.txts, result.scores):
        text = text.strip().replace("−", "-").replace("–", "-")
        if not text:
            continue
        top, bottom = float(min(points[:, 1])) / scale, float(max(points[:, 1])) / scale
        cell = {
            "text": text,
            "x0": round(max(0, float(min(points[:, 0])) / scale), 3),
            "x1": round(max(0, float(max(points[:, 0])) / scale), 3),
            "confidence": round(float(score), 3),
        }
        boxes.append(((top + bottom) / 2, max(1, bottom - top), cell))
    groups = []
    for box in sorted(boxes, key=lambda item: (item[0], item[2]["x0"])):
        if not groups:
            groups.append([box])
            continue
        row = groups[-1]
        mean_y = sum(item[0] for item in row) / len(row)
        mean_height = sum(item[1] for item in row) / len(row)
        if abs(box[0] - mean_y) <= mean_height * 0.55:
            row.append(box)
        else:
            groups.append([box])
    return [_cell_line([item[2] for item in row]) for row in groups]


def _scan_pdf_page(path, index: int, *, bank: bool = False) -> list[dict]:
    import pypdfium2

    with _OCR_LOCK, pypdfium2.PdfDocument(path) as document:
        page = document[index]
        try:
            width, height = page.get_size()
            if bank:
                scale = min(145 / 72, (2_200_000 / (width * height)) ** 0.5)
            else:
                scale = min(175 / 72, (3_500_000 / (width * height)) ** 0.5)
            bitmap = page.render(scale=scale)
            try:
                return _recognize(bitmap.to_pil(), scale)
            finally:
                bitmap.close()
        finally:
            page.close()


def _needs_ocr(page, lines: list[dict], bank: bool) -> bool:
    texts = [line["text"] for line in lines]
    if not texts:
        return bool(page.images or page.curves or page.rects)
    if not page.images:
        return len("".join(texts).strip()) < 30 and bool(page.curves)
    area = page.width * page.height
    table_images = [
        img for img in page.images if area > 0 and
        (img["x1"] - img["x0"]) * (img["bottom"] - img["top"]) >= area * 0.25
    ]
    if not table_images:
        return len("".join(texts).strip()) < 30 and bool(page.curves)
    positioned = page.extract_text_lines(return_chars=False) if bank else lines
    for image in table_images:
        inside = (
            line["text"] for line in positioned if
            image["x0"] <= line["x0"] < image["x1"] and image["top"] <= line["top"] < image["bottom"]
        )
        if not any(_AMOUNT.search(text) and (not bank or _DATE.match(text)) for text in inside):
            return True
    return False


def read_pdf_pages(path, *, bank: bool = False) -> list[DocumentPage]:
    import pdfplumber

    # Fast pre-check via pypdf: vector-outlined/scanned PDFs with 0 text chars and thousands of
    # glyph curves take 10-30s per page in pdfplumber. Skip pdfplumber completely on those pages
    # and go straight to OCR.
    pypdf_has_text: list[bool] | None = None
    try:
        from pypdf import PdfReader

        reader = PdfReader(path)
        pypdf_has_text = [bool((pg.extract_text() or "").strip()) for pg in reader.pages]
    except Exception:
        pypdf_has_text = None

    if pypdf_has_text is not None and len(pypdf_has_text) > 0 and not any(pypdf_has_text):
        pages = []
        if len(pypdf_has_text) > MAX_SCAN_PAGES:
            raise DocumentOcrError(f"Divida o documento em arquivos de até {MAX_SCAN_PAGES} páginas escaneadas.")
        for index in range(len(pypdf_has_text)):
            label = f"Página {index + 1}"
            try:
                lines = _scan_pdf_page(path, index, bank=bank)
            except DocumentOcrError:
                raise
            except Exception as exc:
                raise DocumentOcrError(f"Não foi possível processar a imagem da {label.lower()}.") from exc
            if not lines:
                raise DocumentOcrError(f"{label} ilegível no OCR. Envie uma digitalização mais nítida ou o arquivo original.")
            pages.append(DocumentPage(label, lines, True))
        return pages

    pages = []
    scans = 0
    digital_text_pages = 0
    with pdfplumber.open(path) as pdf:
        for index, page in enumerate(pdf.pages):
            label = f"Página {index + 1}"
            try:
                if pypdf_has_text is not None and index < len(pypdf_has_text) and not pypdf_has_text[index]:
                    lines = []
                    scanned = True
                else:
                    if bank:
                        text = page.extract_text(layout=True) or page.extract_text() or ""
                        lines = [{"text": line} for line in text.splitlines() if line.strip()]
                    else:
                        lines = page.extract_text_lines()
                    page_has_digital_data = any(
                        _AMOUNT.search(line["text"]) and (not bank or _DATE.match(line["text"]))
                        for line in lines
                    )
                    if page_has_digital_data:
                        digital_text_pages += 1
                    # Avoid triggering heavy OCR on trailing logo/chart/blank pages of an already-digital bank PDF
                    if bank and digital_text_pages > 0 and not page.images:
                        scanned = False
                    else:
                        scanned = _needs_ocr(page, lines, bank)
                if scanned:
                    scans += 1
                    if scans > MAX_SCAN_PAGES:
                        raise DocumentOcrError(f"Divida o documento em arquivos de até {MAX_SCAN_PAGES} páginas escaneadas.")
                    try:
                        lines = _scan_pdf_page(path, index, bank=bank)
                    except DocumentOcrError:
                        raise
                    except Exception as exc:
                        raise DocumentOcrError(f"Não foi possível processar a imagem da {label.lower()}.") from exc
                    if not lines:
                        raise DocumentOcrError(f"{label} ilegível no OCR. Envie uma digitalização mais nítida ou o arquivo original.")
                pages.append(DocumentPage(label, lines, scanned))
            finally:
                page.close()
    return pages


def _scan_image(content: bytes, label: str) -> list[DocumentPage]:
    from PIL import Image, ImageOps

    pages = []
    try:
        with _OCR_LOCK, Image.open(io.BytesIO(content)) as source:
            for index in range(source.n_frames if hasattr(source, "n_frames") else 1):
                if index >= MAX_SCAN_PAGES:
                    raise DocumentOcrError(f"Divida a imagem em arquivos de até {MAX_SCAN_PAGES} páginas.")
                source.seek(index)
                width, height = source.size
                if width * height > MAX_IMAGE_PIXELS:
                    raise DocumentOcrError("A imagem excede o tamanho permitido. Reduza a resolução e tente novamente.")
                image = ImageOps.exif_transpose(source)
                scale = min(1, (MAX_PIXELS / (width * height)) ** 0.5)
                if scale < 1:
                    image.thumbnail((int(image.width * scale), int(image.height * scale)), Image.Resampling.LANCZOS)
                lines = _recognize(image)
                if not lines:
                    raise DocumentOcrError(f"{label} ilegível no OCR. Envie uma imagem mais nítida.")
                pages.append(DocumentPage(label if index == 0 else f"{label} · {index + 1}", lines, True))
    except OSError as exc:
        raise DocumentOcrError(f"{label} está em um formato de imagem inválido.") from exc
    return pages


def read_image_pages(path) -> list[DocumentPage]:
    path = Path(path)
    if path.suffix.lower() in IMAGE_EXTENSIONS:
        return _scan_image(path.read_bytes(), "Imagem")
    if path.suffix.lower() not in IMAGE_WORKBOOKS or not zipfile.is_zipfile(path):
        return []
    with zipfile.ZipFile(path) as archive:
        if not any(name.startswith("xl/media/") for name in archive.namelist()):
            return []
    from openpyxl import load_workbook

    pages = []
    with path.open("rb") as source:
        workbook = load_workbook(source, data_only=True, keep_links=False)
        try:
            for sheet in workbook.worksheets:
                for index, image in enumerate(sheet._images, 1):
                    pages.extend(_scan_image(image._data(), f"Aba {sheet.title} · Imagem {index}"))
                    if len(pages) > MAX_SCAN_PAGES:
                        raise DocumentOcrError(f"Divida a planilha em arquivos de até {MAX_SCAN_PAGES} imagens.")
        finally:
            workbook.close()
    return pages
