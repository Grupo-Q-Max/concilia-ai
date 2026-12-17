"""Accounting document audits and reports."""

import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import Response

from app.operations_security_v5 import validate_upload_batch, validate_uploaded_file_v5
from app.schemas import AuditReportRequest


router = APIRouter()

@router.post("/audit/documents")
def audit_document_endpoint(
    file: UploadFile = File(...),
    chart: Optional[UploadFile] = File(None),
    require_scan_review: bool = Form(True),
    scan_review: Optional[str] = Form(None),
    save_history: bool = Form(False),
    authorization: Optional[str] = Header(None),
):
    from tempfile import TemporaryDirectory

    from app.api.audit_history_routes import record_audit
    from app.auth import get_current_user
    from app.engine.audit_documents import AUDIT_EXTENSIONS, AuditDocumentError, audit_document
    from app.engine.document_ocr import DocumentOcrError, ReviewRequired

    user = get_current_user(authorization)
    if Path(file.filename or "").suffix.lower() not in AUDIT_EXTENSIONS:
        raise HTTPException(400, "Envie um arquivo PDF, Excel ou uma imagem PNG, JPG ou TIFF.")
    upload = validate_uploaded_file_v5(file, allowed=AUDIT_EXTENSIONS)
    chart_upload = validate_uploaded_file_v5(chart, allowed={".xls", ".xlsx"}) if chart else None
    with TemporaryDirectory(prefix="concilia-auditoria-") as directory:
        path = Path(directory) / f"documento{upload['suffix']}"
        with path.open("wb") as target:
            shutil.copyfileobj(file.file, target)
        chart_path = None
        if chart_upload:
            chart_path = Path(directory) / f"plano{chart_upload['suffix']}"
            with chart_path.open("wb") as target:
                shutil.copyfileobj(chart.file, target)
        try:
            result = audit_document(path, chart_path, require_review=require_scan_review, scan_review=scan_review)
        except ReviewRequired as exc:
            raise HTTPException(409, detail=exc.detail()) from exc
        except (AuditDocumentError, DocumentOcrError) as exc:
            raise HTTPException(422, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(422, "Não foi possível ler o arquivo. Verifique se ele abre e está no formato original.") from exc

    if save_history:
        return record_audit(user["id"], upload["filename"], chart_upload["filename"] if chart_upload else None, result)
    return result


@router.post("/audit/report-pdf")
def audit_report_pdf_endpoint(payload: AuditReportRequest, authorization: Optional[str] = Header(None)):
    from app.auth import get_current_user
    from app.engine.audit_report import render_audit_report

    get_current_user(authorization)
    return Response(
        render_audit_report(payload),
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="Relatorio_Auditoria.pdf"'},
    )


@router.post("/audit/consolidate-balance")
def audit_consolidate_balance_endpoint(
    files: List[UploadFile] = File(...),
    authorization: Optional[str] = Header(None),
):
    from tempfile import TemporaryDirectory

    from app.auth import get_current_user
    from app.engine.audit_documents import AUDIT_EXTENSIONS, AuditDocumentError
    from app.engine.balance_consolidation import consolidate_balance_files
    from app.engine.document_ocr import DocumentOcrError

    get_current_user(authorization)
    valid_files = [f for f in files if f and f.filename]
    if not valid_files:
        raise HTTPException(400, "Envie ao menos um balancete ou balanço (.xlsx, .xls ou .pdf).")
    uploads = validate_upload_batch(valid_files, allowed=AUDIT_EXTENSIONS)

    with TemporaryDirectory(prefix="concilia-consolidacao-") as directory:
        file_specs = []
        for idx, (uf, meta) in enumerate(zip(valid_files, uploads), start=1):
            target_path = Path(directory) / f"empresa_{idx}{meta['suffix']}"
            with target_path.open("wb") as out_f:
                shutil.copyfileobj(uf.file, out_f)
            file_specs.append((str(target_path), meta["filename"]))

        try:
            return consolidate_balance_files(file_specs)
        except (AuditDocumentError, DocumentOcrError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(
                422,
                "Não foi possível consolidar os arquivos enviados. Verifique se todos são balancetes ou balanços válidos.",
            ) from exc


@router.post("/audit/consolidate-balance/export-excel")
def audit_consolidate_balance_export_endpoint(
    payload: Dict[str, Any] = Body(...),
    authorization: Optional[str] = Header(None),
):
    from tempfile import TemporaryDirectory

    from app.auth import get_current_user
    from app.engine.balance_consolidation import export_balance_consolidation_to_excel

    get_current_user(authorization)
    with TemporaryDirectory(prefix="concilia-consolidacao-xlsx-") as directory:
        out_path = Path(directory) / "Balanco_Consolidado.xlsx"
        export_balance_consolidation_to_excel(payload, str(out_path))
        content = out_path.read_bytes()

    return Response(
        content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="Balanco_Consolidado.xlsx"'},
    )
