"""Accounting document audits and reports."""

import shutil
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import Response

from app.operations_security_v5 import validate_uploaded_file_v5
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
