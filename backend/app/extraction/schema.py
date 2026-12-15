"""Plain data types shared by the pipeline, the API layer and the evaluation script."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

FIELDS = [
    "vendor_name",
    "invoice_number",
    "invoice_date",
    "due_date",
    "currency",
    "subtotal",
    "tax",
    "total",
    "bill_to",
]
MONEY_FIELDS = {"subtotal", "tax", "total"}
DATE_FIELDS = {"invoice_date", "due_date"}


@dataclass
class LineItemData:
    description: str
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    amount: Decimal | None = None


@dataclass
class InvoiceData:
    vendor_name: str | None = None
    invoice_number: str | None = None
    invoice_date: date | None = None
    due_date: date | None = None
    currency: str | None = None
    subtotal: Decimal | None = None
    tax: Decimal | None = None
    total: Decimal | None = None
    bill_to: str | None = None
    line_items: list[LineItemData] = field(default_factory=list)
    confidence: dict[str, float] = field(default_factory=dict)
    method: str = "heuristic"

    def to_json(self) -> dict[str, Any]:
        """JSON-safe dict (dates as ISO strings, money as strings to keep precision)."""
        d = asdict(self)
        for k, v in list(d.items()):
            d[k] = _jsonable(v)
        d["line_items"] = [{k: _jsonable(v) for k, v in li.items()} for li in d["line_items"]]
        return d


def _jsonable(v: Any) -> Any:
    if isinstance(v, Decimal):
        return format(v, "f")
    if isinstance(v, date):
        return v.isoformat()
    return v
