"""Read payroll movements and group postings by event and department."""

import re
import unicodedata
from hashlib import sha256
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from app.engine.parser import universal_read_spreadsheet

_CENT = Decimal("0.01")
_EVENT = re.compile(r"^(\d+)\s*[-–—]\s*(\S.*)$")
_TYPES = {
    "P": "Provento", "PROVENTO": "Provento", "PROVENTOS": "Provento",
    "D": "Desconto", "DESCONTO": "Desconto", "DESCONTOS": "Desconto",
    "I": "Informativo", "INFORMATIVO": "Informativo", "INFORMATIVOS": "Informativo",
}
_NAME = {"NOME", "EMPREGADO", "FUNCIONARIO", "NOME DO FUNCIONARIO", "COLABORADOR", "NOME DO EMPREGADO"}
_CODE = {"MATRICULA", "CODIGO", "CODIGO DO EMPREGADO", "CODIGO DO FUNCIONARIO"}
_DEPT = {"DPTO", "DEPTO", "DEPARTAMENTO", "SETOR", "NOME DO DEPARTAMENTO"}
_AMOUNT = {"VALOR CALCULADO", "VALOR", "VALOR DO EVENTO"}
_KIND = {"TIPO", "TIPO DO EVENTO", "PROVENTO OU DESCONTO", "NATUREZA"}
_EVENT_NAME = {"EVENTO", "RUBRICA", "DESCRICAO DO EVENTO"}
_EVENT_CODE = {"CODIGO DO EVENTO", "CODIGO EVENTO", "CODIGO DA RUBRICA"}


def _text(value):
    text = "" if value is None else str(value).strip()
    return "" if text.lower() in {"nan", "none", "<na>"} else text


def _key(value):
    ascii_text = unicodedata.normalize("NFKD", _text(value)).encode("ascii", "ignore").decode()
    return " ".join(re.findall(r"[A-Z0-9]+", ascii_text.upper()))


def _column(headers, labels):
    return next((index for index, value in enumerate(headers) if value in labels), None)


def _fields(row, labels):
    headers = [_key(value) for value in row]
    return {
        role: (start, next((index for index in range(start + 1, len(headers)) if headers[index]), len(headers)))
        for role, choices in labels.items() if (start := _column(headers, choices)) is not None
    }


def _value(row, fields, role):
    start, end = fields.get(role, (0, 0))
    return next((_text(value) for value in row[start:end] if _text(value)), "")


def _employee_code(value):
    return str(int(value.split(".")[0])) if re.fullmatch(r"\d+(?:\.0+)?", value) else _key(value)


def _amount(value, row_number):
    text = value.replace("R$", "").replace(" ", "").strip()
    if text == "-":
        return Decimal(0)
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    try:
        amount = Decimal(text)
        if not amount.is_finite() or abs(amount) >= 10**12:
            raise ValueError
        return amount.quantize(_CENT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Valor inválido nos movimentos da folha na linha {row_number}.") from exc


@dataclass(frozen=True, slots=True)
class PayrollEmployee:
    name: str
    registration: str

    @property
    def employee_id(self):
        return f"registro:{self.registration}" if self.registration else f"nome:{_key(self.name)}"


@dataclass(frozen=True, slots=True)
class Movement(PayrollEmployee):
    event_code: str
    event: str
    kind: str
    amount: Decimal


def read_movements(path):
    fields = {}
    block = None
    movements = []
    labels = {"name": _NAME, "code": _CODE, "amount": _AMOUNT, "kind": _KIND, "event": _EVENT_NAME, "event_code": _EVENT_CODE}
    for row_number, row in enumerate(universal_read_spreadsheet(str(path)).itertuples(index=False, name=None), 1):
        values = [_text(value) for value in row if _text(value)]
        if not values:
            continue
        if len(values) == 1 and (match := _EVENT.fullmatch(values[0])):
            block = match.groups()
            continue
        if _key(values[0]) in _CODE | _NAME | _EVENT_NAME | _EVENT_CODE:
            header = _fields(row, labels)
            if {"name", "amount", "kind"} <= header.keys():
                fields = header
                block = None
                continue
        if not fields:
            continue
        name = _value(row, fields, "name")
        registration = _employee_code(_value(row, fields, "code"))
        event = _value(row, fields, "event")
        amount = _value(row, fields, "amount")
        raw_type = _value(row, fields, "kind")
        if not name or (not amount and not raw_type):
            continue
        if not event and (not block or not registration.isdecimal()):
            continue
        kind = _TYPES.get(_key(raw_type))
        if not kind:
            raise ValueError(f"Tipo de evento inválido nos movimentos da folha na linha {row_number}.")
        code = _value(row, fields, "event_code")
        if not event:
            code, event = block
        elif not code and (match := _EVENT.fullmatch(event)):
            code, event = match.groups()
        movements.append(Movement(name, registration, code, event, kind, _amount(amount, row_number)))
    if not movements:
        raise ValueError("Nenhum movimento encontrado. Confira as colunas de funcionário, evento, valor e tipo.")
    return movements


def read_departments(path):
    fields = {}
    by_code, by_name = defaultdict(set), defaultdict(set)
    options = {}
    for row in universal_read_spreadsheet(str(path), min_csv_columns=2).itertuples(index=False, name=None):
        values = [_text(value) for value in row if _text(value)]
        if not values:
            continue
        if _key(values[0]) in _DEPT | _NAME | _CODE:
            header = _fields(row, {"department": _DEPT, "name": _NAME, "code": _CODE})
            if "department" in header and {"name", "code"} & header.keys():
                fields = header
                continue
        if not fields:
            continue
        department = _value(row, fields, "department")
        name = _key(_value(row, fields, "name"))
        registration = _employee_code(_value(row, fields, "code"))
        if not department or not (name or registration):
            continue
        department = options.setdefault(_key(department), department)
        if name:
            by_name[name].add(department)
        if registration:
            by_code[registration].add(department)
    if not fields:
        raise ValueError("Informe as colunas DPTO e Empregado ou Matrícula no relatório de departamentos.")
    return by_code, by_name, options


def department_employee_key(registration, name):
    code = _employee_code(_text(registration))
    name = _key(name)
    return sha256(f"{code}\n{name}".encode()).hexdigest() if code and name else None


def resolve_departments(records, roster_path, assignments, saved_departments=None):
    by_code, by_name, options = read_departments(roster_path) if roster_path else ({}, {}, {})
    saved_departments = saved_departments or {}
    employees = {}
    counts = Counter(row.employee_id for row in records)
    for row in records:
        previous = employees.setdefault(row.employee_id, row)
        if _key(previous.name) != _key(row.name):
            raise ValueError("O relatório tem nomes diferentes na mesma matrícula. Confira o relatório enviado.")
    same_names = Counter(_key(row.name) for row in employees.values())
    departments, pending = {}, []
    for employee_id, row in employees.items():
        name = _key(row.name)
        candidates = by_code.get(row.registration) or (by_name.get(name, set()) if same_names[name] == 1 else set())
        registry_key = department_employee_key(row.registration, row.name)
        department = assignments.get(employee_id)
        if not department and len(candidates) == 1:
            department = next(iter(candidates))
        if not department and not candidates:
            department = saved_departments.get(registry_key)
        if department:
            departments[employee_id] = options.setdefault(_key(department), department)
        else:
            pending.append({
                "id": employee_id, "name": row.name, "registration": row.registration, "movements": counts[employee_id],
                "reason": "Vínculo ambíguo" if len(candidates) > 1 or same_names[name] > 1 else "Departamento não localizado",
            })

    review = {
        "employee_count": len(employees),
        "pending": sorted(pending, key=lambda row: _key(row["name"])),
        "departments": sorted(options.values(), key=_key),
    }
    return departments, review


def build_payroll(movements_path, roster_path, assignments, saved_departments=None):
    movements = read_movements(movements_path)
    departments, review = resolve_departments(movements, roster_path, assignments, saved_departments)
    grouped = {}
    totals = defaultdict(lambda: Decimal(0))
    department_totals = defaultdict(lambda: defaultdict(lambda: Decimal(0)))
    for row in movements:
        totals[row.kind] += row.amount
        if review["pending"]:
            continue
        department = departments[row.employee_id]
        department_totals[department][row.kind] += row.amount
        key = (row.kind, row.event_code, _key(row.event), department)
        entry = grouped.setdefault(key, {
            "id": str(len(grouped) + 1), "kind": row.kind, "event_code": row.event_code, "event": row.event,
            "department": department, "amount": Decimal(0),
        })
        entry["amount"] += row.amount
    ordered = sorted(grouped.values(), key=lambda row: (
        row["kind"] == "Informativo", row["kind"], _key(row["department"]),
        int(row["event_code"]) if row["event_code"].isdigit() else 0, _key(row["event"]),
    ))
    return {
        **review,
        "movement_count": len(movements),
        "summary": [dict(row, amount=str(row["amount"])) for row in ordered if row["kind"] != "Informativo"],
        "informational": [dict(row, amount=str(row["amount"])) for row in ordered if row["kind"] == "Informativo"],
        "department_totals": [
            {"department": department, "earnings": str(items["Provento"]), "deductions": str(items["Desconto"]),
             "informational": str(items["Informativo"]), "net": str(items["Provento"] - items["Desconto"])}
            for department, items in sorted(department_totals.items(), key=lambda pair: _key(pair[0]))
        ],
        "totals": {
            "earnings": str(totals["Provento"]), "deductions": str(totals["Desconto"]), "informational": str(totals["Informativo"]),
            "net": str(totals["Provento"] - totals["Desconto"]),
        },
    }
