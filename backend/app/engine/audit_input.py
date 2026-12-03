import unicodedata
from decimal import Decimal
from typing import Any

from app.engine.balance_sheet_parser import _looks_like_currency, parse_currency


class AuditDocumentError(ValueError):
    pass


def normalize(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).lower().split())


def read_amount(value: Any) -> Decimal | None:
    if isinstance(value, str):
        value = value.replace("−", "-").strip()
    if not _looks_like_currency(value):
        return None
    amount = parse_currency(value)
    return amount if amount.is_finite() else None


def cell_at(row: list, index: int | None) -> Any:
    return row[index] if index is not None and index < len(row) else None
