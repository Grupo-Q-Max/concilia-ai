"""Read provision and employer charge reports without counting their printed totals as details."""

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from app.engine.parser import universal_read_spreadsheet
from app.engine.payroll import PayrollEmployee, _amount, _employee_code, _fields, _key, _text, _value, resolve_departments

PayrollReportType = Literal["movements", "vacation", "thirteenth", "employer_charges"]

REPORT_FILENAMES = {
    "movements": "lancamentos_folha.xlsx",
    "vacation": "provisao_ferias_por_departamento.xlsx",
    "thirteenth": "provisao_13_salario_por_departamento.xlsx",
    "employer_charges": "encargos_empresa_por_departamento.xlsx",
}

_EMPLOYEE_FIELDS = {
    "registration": {"CODIGO", "MATRICULA", "CODIGO DO EMPREGADO"},
    "name": {"NOME DO EMPREGADO", "NOME FUNCIONARIO", "NOME DO FUNCIONARIO", "EMPREGADO", "NOME"},
}
_CONTRIBUTIONS = {
    "INSS Empresa": {"INSS EMPRESA", "INSS EMP", "INSS PATRONAL"},
    "INSS RAT": {"INSS RAT", "RAT"},
    "INSS Terc.": {"INSS TERC", "INSS TERCEIROS"},
}
_FGTS = {"FGTS": {"FGTS"}}
_LAST_FIELDS = {"PIS": {"PIS"}, "Total": {"TOTAL"}}
_CHARGE_FIELDS = {
    "Remuneração": {"REMUNERACAO"},
    **_FGTS,
    "FGTS Rescisório": {"FGTS RESCISORIO"},
    **_CONTRIBUTIONS,
    "Deduções": {"DEDUCOES"},
    **_LAST_FIELDS,
}
_VACATION_ITEMS = (
    "Valor transferido", "Saldo prov. anterior", "Provisão do mês", "Diferença no mês", "Provisionado no mês",
    "Gozadas no mês", "Indenizadas no mês", "Estorno de férias", "Valor a transferir", "Saldo atual",
)
_THIRTEENTH_ITEMS = (
    "Valor transferido", "Saldo prov. anterior", "Provisão do mês", "Ajuste no mês", "Provisionado no mês",
    "13º pago no mês", "13º adiant. no mês", "Estorno de 13º", "Valor a transferir", "Saldo atual",
)


@dataclass(frozen=True, slots=True)
class DepartmentLine(PayrollEmployee):
    item: str
    amounts: tuple[Decimal, ...]


def _header(rows, fields):
    for index, row in enumerate(rows):
        layout = _fields(row, fields)
        if layout.keys() == fields.keys():
            return index, layout
    raise ValueError("O cabeçalho do arquivo não corresponde ao relatório selecionado.")


def _values(row, layout, columns, number):
    return tuple(_amount(_value(row, layout, label), number) for label in columns)


def _read_employer_charges(rows):
    columns = (
        "Remuneração", "FGTS", "FGTS Rescisório", "INSS Empresa",
        "INSS Terc.", "INSS RAT", "Deduções", "PIS", "Total",
    )
    index, layout = _header(rows, {**_EMPLOYEE_FIELDS, **_CHARGE_FIELDS})
    label_end = layout["Remuneração"][0]
    lines, printed = [], {}
    seen = set()
    for number, row in enumerate(rows[index + 1:], index + 2):
        name = _value(row, layout, "name")
        registration = _employee_code(_value(row, layout, "registration"))
        if not any(_key(value) == "TOTAL" for value in row[:label_end]):
            continue
        amounts = _values(row, layout, columns, number)
        if registration.isdecimal() and name:
            line = DepartmentLine(name, registration, "", amounts)
            if line.employee_id in seen:
                raise ValueError(f"Matrícula repetida no relatório de encargos, linha {number}.")
            seen.add(line.employee_id)
            lines.append(line)
        elif not registration:
            printed[""] = amounts
    return columns, ("",), lines, printed


def _read_provision(rows, report_type):
    principal = "Férias" if report_type == "vacation" else "13º Salário"
    primary = {principal: {"FERIAS"} if report_type == "vacation" else {"13O SALARIO", "13 SALARIO", "DECIMO TERCEIRO SALARIO"}}
    items = _VACATION_ITEMS if report_type == "vacation" else _THIRTEENTH_ITEMS
    labels = {_key(item): item for item in items}
    index, header = _header(rows, {**_EMPLOYEE_FIELDS, **primary, "Total": {"TOTAL"}})
    charges = {**_CONTRIBUTIONS, **_FGTS, "PIS": {"PIS"}}
    offset, _ = _header(rows[index + 1:index + 5], charges)
    charge_header_index = index + offset + 1
    merged_header = tuple(
        charge if _text(charge) else top for charge, top in zip(rows[charge_header_index], rows[index])
    )
    columns = (principal, *charges, "Total")
    layout = _fields(merged_header, {**_EMPLOYEE_FIELDS, **primary, **charges, "Total": {"TOTAL"}})
    if not all(column in layout for column in columns):
        raise ValueError("Não foi possível identificar as colunas de valores e encargos da provisão.")
    name_start = header["name"][0]
    label_end = layout[principal][0]
    lines, printed = [], {}
    by_employee = defaultdict(set)
    name = registration = ""
    in_total = False
    for number, row in enumerate(rows[charge_header_index + 1:], charge_header_index + 2):
        code = _value(row, header, "registration")
        if _key(code) == "TOTAL GERAL":
            in_total = True
            continue
        candidate = _employee_code(code)
        if candidate.isdecimal() and _text(row[name_start]):
            name = _text(row[name_start])
            registration = candidate
            in_total = False
            continue
        item = next(
            (labels[key] for value in reversed(row[name_start + 1:label_end]) if (key := _key(value)) in labels),
            None,
        )
        if item is None or not (in_total or registration):
            continue
        amounts = _values(row, layout, columns, number)
        if in_total:
            if item in printed:
                raise ValueError("O arquivo tem mais de um total geral para a mesma linha de provisão.")
            printed[item] = amounts
            continue
        line = DepartmentLine(name, registration, item, amounts)
        if item in by_employee[line.employee_id]:
            raise ValueError(f"Linha de provisão repetida para a mesma matrícula, linha {number}.")
        by_employee[line.employee_id].add(item)
        lines.append(line)
    expected_items = set(items)
    if any(found != expected_items for found in by_employee.values()):
        raise ValueError("O arquivo contém um quadro de provisão incompleto. Confira o relatório original.")
    return columns, items, lines, printed


def build_department_report(path, roster_path, assignments, report_type, saved_departments=None):
    rows = list(universal_read_spreadsheet(str(path)).itertuples(index=False, name=None))
    columns, items, lines, printed = (
        _read_employer_charges(rows) if report_type == "employer_charges" else _read_provision(rows, report_type)
    )
    if not lines:
        raise ValueError("Nenhuma linha por funcionário encontrada no relatório.")
    departments, review = resolve_departments(lines, roster_path, assignments, saved_departments)
    totals = {item: [Decimal("0.00")] * len(columns) for item in items}
    by_department = defaultdict(lambda: {item: [Decimal("0.00")] * len(columns) for item in items})
    for line in lines:
        for index, amount in enumerate(line.amounts):
            totals[line.item][index] += amount
            if not review["pending"]:
                by_department[departments[line.employee_id]][line.item][index] += amount
    if printed and printed != {item: tuple(amounts) for item, amounts in totals.items()}:
        raise ValueError("A soma dos funcionários não confere com o total geral do relatório. Confira o arquivo de origem.")

    def serialize(values):
        return [{"item": item, "amounts": [str(amount) for amount in values[item]]} for item in items]

    return {
        **review,
        "columns": columns,
        "has_items": report_type != "employer_charges",
        "department_rows": [
            {"department": department, "rows": serialize(values)}
            for department, values in sorted(by_department.items(), key=lambda pair: _key(pair[0]))
        ],
        "total_rows": serialize(totals),
    }
