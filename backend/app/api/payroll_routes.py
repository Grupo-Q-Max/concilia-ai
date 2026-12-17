"""Payroll reports, company department assignments and review spreadsheets."""

import json
import shutil
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from openpyxl import load_workbook
from pydantic import BaseModel, Field

from app.auth import require_authenticated_user
from app.engine.payroll import build_payroll, department_employee_key
from app.engine.payroll_registry import company_cnpj, record_payroll_review, save_departments, saved_departments, valid_competence
from app.engine.payroll_reports import REPORT_FILENAMES, PayrollReportType, build_department_report
from app.engine.tab_export import make_workbook
from app.operations_security_v5 import validate_uploaded_file_v5

router = APIRouter(prefix="/payroll", dependencies=[Depends(require_authenticated_user)])
_FORMATS = {".xls", ".xlsx", ".xlsm", ".csv"}
_WORKSHEET = "Departamentos pendentes"
_EDIT_COLUMNS = ("Chave do vínculo", "Funcionário", "Matrícula", "Departamento")
_EXCEL = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class PayrollDepartment(BaseModel):
    name: str = Field(min_length=1, max_length=250)
    registration: str = Field(default="", max_length=100)
    department: str = Field(default="", max_length=160)


class PayrollDepartmentConfirmation(BaseModel):
    cnpj: str
    competence: str
    rows: list[PayrollDepartment] = Field(min_length=1, max_length=10_000)


class PayrollPendingRow(PayrollDepartment):
    key: str = Field(min_length=1, max_length=450)


def _scope(cnpj, competence):
    if not cnpj and not competence:
        return None
    normalized = company_cnpj(cnpj)
    if not normalized or not valid_competence(competence):
        raise HTTPException(422, "Informe o CNPJ e a competência da folha.")
    return normalized, competence


def _excel_response(workbook, filename):
    return Response(workbook.getvalue(), media_type=_EXCEL,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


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


def _read_report(movements, roster, assignments, report_type, previous_departments):
    uploads = {"movimentos": movements}
    if roster is not None:
        uploads["departamentos"] = roster
    departments = _json_fields(assignments)
    with TemporaryDirectory(prefix="concilia-folha-") as directory:
        paths = {}
        for name, upload in uploads.items():
            extension = validate_uploaded_file_v5(upload, _FORMATS)["suffix"]
            path = paths[name] = Path(directory) / (name + extension)
            with path.open("wb") as target:
                shutil.copyfileobj(upload.file, target)
        try:
            source = paths["movimentos"]
            roster_path = paths.get("departamentos")
            if report_type == "movements":
                return build_payroll(source, roster_path, departments, previous_departments)
            return build_department_report(source, roster_path, departments, report_type, previous_departments)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc


@router.post("/preview")
def payroll_preview(
    movements: UploadFile = File(...),
    roster: UploadFile | None = File(None),
    assignments: str = Form("{}"),
    report_type: PayrollReportType = Form("movements"),
    cnpj: str = Form(""),
    competence: str = Form(""),
    reuse_departments: bool = Form(True),
    user=Depends(require_authenticated_user),
):
    scope = _scope(cnpj, competence)
    previous = saved_departments(user["id"], *scope) if scope and reuse_departments else {}
    report = _read_report(movements, roster, assignments, report_type, previous)
    if scope:
        record_payroll_review(user["id"], *scope, report_type, report)
    return report


@router.post("/departments/confirm")
def confirm_departments(payload: PayrollDepartmentConfirmation, user=Depends(require_authenticated_user)):
    scope = _scope(payload.cnpj, payload.competence)
    if not scope:
        raise HTTPException(422, "Informe o CNPJ e a competência para salvar os departamentos.")
    assignments = {}
    for row in payload.rows:
        key = department_employee_key(row.registration, row.name)
        department = row.department.strip()
        if not key or not department or key in assignments:
            raise HTTPException(422, "Confira as matrículas e os departamentos dos vínculos selecionados.")
        assignments[key] = department
    save_departments(user["id"], *scope, assignments)
    return {"saved": len(assignments)}


@router.post("/departments/sheet")
def download_pending_departments(rows: list[PayrollPendingRow]):
    if not 1 <= len(rows) <= 10_000 or len({row.key for row in rows}) != len(rows):
        raise HTTPException(422, "Confira a lista de departamentos pendentes.")
    details = [dict(zip(_EDIT_COLUMNS, (row.key, row.name, row.registration, row.department))) for row in rows]
    return _excel_response(make_workbook({_WORKSHEET: details}), "departamentos_pendentes.xlsx")


@router.post("/departments/sheet/import")
def import_pending_departments(sheet: UploadFile = File(...)):
    validate_uploaded_file_v5(sheet, {".xlsx"})
    try:
        workbook = load_workbook(sheet.file, read_only=True, data_only=False)
        try:
            rows = workbook[_WORKSHEET].iter_rows(max_col=len(_EDIT_COLUMNS))
            if tuple(cell.value for cell in next(rows)) != _EDIT_COLUMNS:
                raise ValueError
            assignments = {}
            seen = set()
            for index, cells in enumerate(rows, start=1):
                if index > 10_000 or any(cell.data_type == "f" for cell in cells):
                    raise ValueError
                key, name, registration, department = (cell.value for cell in cells)
                if all(value is None for value in (key, name, registration, department)):
                    continue
                if not isinstance(key, str) or not 1 <= len(key) <= 450 or key in seen:
                    raise ValueError
                seen.add(key)
                if department is not None:
                    if not isinstance(department, str) or len(department) > 160:
                        raise ValueError
                    if department.strip():
                        assignments[key] = department.strip()
        finally:
            workbook.close()
    except (KeyError, StopIteration, ValueError, OSError) as exc:
        raise HTTPException(422, "Use a planilha de pendências exportada pelo programa e preencha o departamento como texto.") from exc
    return {"assignments": assignments}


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
    roster: UploadFile | None = File(None),
    assignments: str = Form("{}"),
    accounts: str = Form("{}"),
    report_type: PayrollReportType = Form("movements"),
    cnpj: str = Form(""),
    competence: str = Form(""),
    reuse_departments: bool = Form(True),
    user=Depends(require_authenticated_user),
):
    scope = _scope(cnpj, competence)
    previous = saved_departments(user["id"], *scope) if scope and reuse_departments else {}
    report = _read_report(movements, roster, assignments, report_type, previous)
    if report["pending"]:
        raise HTTPException(409, "Preencha os departamentos pendentes antes de exportar.")
    if report_type == "movements":
        entries = _json_fields(accounts, accounts=True)
        workbook = make_workbook(
            _export_sheets(report, entries), money_fields={"Valor", "Proventos", "Descontos", "Informativos", "Líquido"},
        )
    else:
        workbook = make_workbook(_department_sheets(report), money_fields=set(report["columns"]))
    if scope:
        record_payroll_review(user["id"], *scope, report_type, report)
    return _excel_response(workbook, REPORT_FILENAMES[report_type])
