"""Authenticated, stateless imports and exports for payroll postings."""

import json
import shutil
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response

from app.auth import require_authenticated_user
from app.engine.payroll import build_payroll
from app.engine.payroll_reports import REPORT_FILENAMES, PayrollReportType, build_department_report
from app.engine.tab_export import make_workbook
from app.operations_security_v5 import validate_uploaded_file_v5

router = APIRouter(prefix="/payroll", dependencies=[Depends(require_authenticated_user)])
_FORMATS = {".xls", ".xlsx", ".xlsm", ".csv"}


def _json_fields(payload, *, accounts=False):
    try:
        values = json.loads(payload)
        if not isinstance(values, dict) or len(values) > 10_000:
            raise ValueError
        for key, value in values.items():
            if accounts:
                if not isinstance(value, dict) or value.keys() - {"debit", "credit"}:
                    raise ValueError
                fields = value.values()
            else:
                fields = [value]
            if not 1 <= len(key) <= 250 or any(not isinstance(text, str) or len(text) > 160 for text in fields):
                raise ValueError
        return values if accounts else {key: value.strip() for key, value in values.items()}
    except (TypeError, ValueError) as exc:
        raise HTTPException(422, "Preenchimento inválido. Confira os departamentos e as contas informadas.") from exc


def _read_report(movements, roster, assignments, report_type):
    uploads = (movements, roster)
    extensions = [validate_uploaded_file_v5(upload, _FORMATS)["suffix"] for upload in uploads]
    departments = _json_fields(assignments)
    with TemporaryDirectory(prefix="concilia-folha-") as directory:
        paths = [Path(directory) / (name + extension) for name, extension in zip(("movimentos", "departamentos"), extensions)]
        for upload, path in zip(uploads, paths):
            with path.open("wb") as target:
                shutil.copyfileobj(upload.file, target)
        try:
            if report_type == "movements":
                return build_payroll(*paths, departments)
            return build_department_report(*paths, departments, report_type)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc


@router.post("/preview")
def payroll_preview(
    movements: UploadFile = File(...),
    roster: UploadFile = File(...),
    assignments: str = Form("{}"),
    report_type: PayrollReportType = Form("movements"),
):
    return _read_report(movements, roster, assignments, report_type)


def _export_sheets(report, accounts):
    postings, informational = [], []
    for row in [*report["summary"], *report["informational"]]:
        amount = Decimal(row["amount"])
        department = row["department"]
        event = f"{row['event_code']} - {row['event']}" if row["event_code"] else row["event"]
        if row["kind"] == "Informativo":
            informational.append({"Evento": event, "Dpto": department, "Valor": amount})
            continue
        account = accounts.get(row["id"], {})
        postings.append({
            "Provento ou desconto": row["kind"], "Evento": event, "Dpto": department, "Valor": amount,
            "Débito": account.get("debit", "").strip(), "Crédito": account.get("credit", "").strip(),
        })
    sheets = {
        "Resumo lançamentos": postings,
        "Totais por departamento": [
            {"Dpto": row["department"], "Proventos": Decimal(row["earnings"]), "Descontos": Decimal(row["deductions"]),
             "Informativos": Decimal(row["informational"]), "Líquido": Decimal(row["net"])}
            for row in report["department_totals"]
        ],
    }
    if informational:
        sheets["Informativos"] = informational
    return sheets


def _department_sheets(report):
    def rows(department, values):
        for value in values:
            heading = {"Dpto": department}
            if report["has_items"]:
                heading["Linha da provisão"] = value["item"]
            heading.update(zip(report["columns"], map(Decimal, value["amounts"]), strict=True))
            yield heading

    return {
        "Por departamento": [
            row for section in report["department_rows"] for row in rows(section["department"], section["rows"])
        ],
        "Total geral": list(rows("Total geral", report["total_rows"])),
    }


@router.post("/export")
def payroll_export(
    movements: UploadFile = File(...),
    roster: UploadFile = File(...),
    assignments: str = Form("{}"),
    accounts: str = Form("{}"),
    report_type: PayrollReportType = Form("movements"),
):
    report = _read_report(movements, roster, assignments, report_type)
    if report["pending"]:
        raise HTTPException(409, "Preencha os departamentos pendentes antes de exportar.")
    if report_type == "movements":
        entries = _json_fields(accounts, accounts=True)
        workbook = make_workbook(
            _export_sheets(report, entries), money_fields={"Valor", "Proventos", "Descontos", "Informativos", "Líquido"},
        )
    else:
        workbook = make_workbook(_department_sheets(report), money_fields=set(report["columns"]))
    return Response(
        workbook.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{REPORT_FILENAMES[report_type]}"'},
    )
