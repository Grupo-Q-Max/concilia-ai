"""Read Q-MAX Livro Razão exports while preserving lots and posting sides."""

import re
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from pdfplumber.utils import extract_words

from app.engine.audit_input import cell_at, normalize, read_amount
from app.engine.balance_sheet_parser import _clean_code, _normalize_classification
from app.engine.elyon_processor import _parse_date


_ACCOUNT_LINE = re.compile(r"^conta:\s*(\S+)\s+-\s+(\d+(?:\.\d+)*)\s+(.+)$", re.I)
_PERIOD_DATES = re.compile(r"\b(?:\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2})\b")
_ZERO = Decimal(0)
_HEADINGS = {
    "data": "date", "lote": "lot", "historico": "history",
    "ctacpart": "counterpart", "contrapartida": "counterpart", "contacontrapartida": "counterpart",
    "debito": "debit", "credito": "credit", "saldo": "period_balance", "saldoexercicio": "balance",
    "origem": "origin", "origemlancamento": "origin",
}
_REQUIRED = {"date", "lot", "history", "debit", "credit"}


@dataclass(frozen=True)
class LedgerAccount:
    code: str
    classification: str
    name: str


@dataclass
class LedgerEntry:
    account: LedgerAccount
    date: date | None
    lot: str
    history: str
    counterpart: str
    debit: Decimal | None
    credit: Decimal | None
    previous: Decimal | None
    balance: Decimal | None
    origin: str
    source: str

    @property
    def movement(self) -> Decimal | None:
        if self.debit is None or self.credit is None:
            return None
        return self.debit - self.credit


@dataclass
class LedgerReader:
    entries: list[LedgerEntry] = field(default_factory=list)
    balances: dict[str, Decimal | None] = field(default_factory=dict)
    periods: set[tuple[date, date]] = field(default_factory=set)
    invalid_period: bool = False
    account: LedgerAccount | None = None

    def read_period(self, line: str) -> None:
        values = [_parse_date(text) for text in _PERIOD_DATES.findall(line)]
        if len(values) == 2 and values[0] and values[1] and values[0] <= values[1]:
            self.periods.add((values[0], values[1]))
        else:
            self.invalid_period = True

    @property
    def period(self) -> tuple[date, date] | None:
        if len(self.periods) == 1 and not self.invalid_period:
            return next(iter(self.periods))
        return None

    def read_entry(self, values: dict[str, Any], source: str) -> None:
        if self.account is None:
            return
        history = " ".join(str(values.get("history") or "").split())
        balance = read_amount(values.get("balance"))
        if normalize(history) == "saldo anterior":
            if balance is not None:
                self.balances[self.account.code] = balance
            return
        lot = _clean_code(values.get("lot"))
        counterpart = _clean_code(values.get("counterpart"))
        raw_debit, raw_credit = values.get("debit"), values.get("credit")
        if not (values.get("date") or lot or raw_debit or raw_credit):
            return
        self.entries.append(LedgerEntry(
            account=self.account, date=_parse_date(values.get("date")), lot=lot, history=history,
            counterpart="" if counterpart in {"0", "-", "—"} else counterpart,
            debit=read_amount(raw_debit) if str(raw_debit or "").strip() not in {"", "-", "—"} else _ZERO,
            credit=read_amount(raw_credit) if str(raw_credit or "").strip() not in {"", "-", "—"} else _ZERO,
            previous=self.balances.get(self.account.code), balance=balance,
            origin=str(values.get("origin") or "").strip(), source=source,
        ))
        self.balances[self.account.code] = balance


def _heading(text: Any) -> str | None:
    return _HEADINGS.get(re.sub(r"[\W_]", "", normalize(text)))


def read_ledger_sheet(rows: list[list]) -> LedgerReader | None:
    reader = LedgerReader()
    columns = {}
    for index, row in enumerate(rows, 1):
        filled = [cell for cell in row if normalize(cell)]
        if not filled:
            continue
        label = normalize(filled[0])
        if label.startswith("periodo:"):
            reader.read_period(" ".join(str(cell) for cell in filled))
        elif label == "data":
            header = {key: col for col, cell in enumerate(row) if (key := _heading(cell))}
            if _REQUIRED <= header.keys():
                columns = header
        elif columns and label == "conta:":
            reader.account = LedgerAccount(
                _clean_code(filled[1]) if len(filled) > 1 else "",
                _normalize_classification(filled[2]) if len(filled) > 2 else "",
                " ".join(" ".join(str(cell) for cell in filled[3:]).split()),
            )
        elif label.startswith(("total da conta", "sistema licenciado")):
            reader.account = None
        elif columns and reader.account:
            values = {key: cell_at(row, col) for key, col in columns.items()}
            reader.read_entry(values, f"Linha {index}")
    return reader if columns else None


def read_ledger_pdf_page(reader: LedgerReader, lines: list[dict], page_number: int) -> bool:
    header = None
    start_index = 0
    for index, line in enumerate(lines):
        text = normalize(line["text"])
        if not text.startswith("data ") or "lote" not in text or "historico" not in text:
            continue
        columns = {key: word for word in extract_words(line["chars"], x_tolerance=1.3)
                   if (key := _heading(word["text"]))}
        if _REQUIRED <= columns.keys():
            header, start_index = columns, index + 1
            break
    if header is None:
        return False
    for line in lines[:start_index]:
        if normalize(line["text"]).startswith("periodo:"):
            reader.read_period(line["text"])

    trailing = sorted((word["x1"], role, word["x0"]) for role, word in header.items()
                      if role not in {"date", "lot", "history"})
    fields = ["date", "lot", "history", *(role for _, role, _ in trailing)]
    bounds = [header["lot"]["x0"] - 5, header["history"]["x0"] - 1]
    bounds.append((trailing[0][0] + trailing[0][2]) / 2)
    bounds.extend((left[0] + right[0]) / 2 for left, right in zip(trailing, trailing[1:]))
    previous_entry = None

    for line in lines[start_index:]:
        raw = line["text"].strip()
        text = normalize(raw)
        if text.startswith("conta:"):
            match = _ACCOUNT_LINE.match(raw)
            reader.account = (LedgerAccount(match[1], match[2], " ".join(match[3].split())) if match
                              else LedgerAccount("", "", raw.partition(":")[2].strip()))
            previous_entry = None
            continue
        if text.startswith("sistema licenciado"):
            break
        if text.startswith("total da conta"):
            reader.account = None
            previous_entry = None
            continue
        if reader.account is None:
            continue
        words = {field: [] for field in fields}
        for word in extract_words(line["chars"], x_tolerance=1.3):
            words[fields[bisect_right(bounds, word["x1"])]].append(word["text"])
        values = {field: " ".join(parts) for field, parts in words.items()}
        if previous_entry and values["history"] and not any(value for key, value in values.items() if key != "history"):
            previous_entry.history += f" {values['history']}"
            continue
        count = len(reader.entries)
        reader.read_entry(values, f"Página {page_number}")
        previous_entry = reader.entries[-1] if len(reader.entries) > count else None
    return True
