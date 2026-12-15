"""Extraction from spreadsheet grids (Excel / CSV).

Handles two common shapes:
  1. "Form" layout: label cells with the value to the right or below, plus a
     line-item table with a header row (Description | Qty | Unit Price | Amount).
  2. "Export" layout: one header row, one row per line item, with invoice-level
     columns (invoice number, vendor, date, ...) repeated on every row.
Anything still missing is filled from the generic text heuristics run on the
rendered grid.
"""
from __future__ import annotations

import re
from decimal import Decimal

from .heuristics import extract_from_text
from .normalize import detect_currency, guess_dayfirst, parse_amount
from .normalize import parse_date as _parse_date

_DAYFIRST: list[bool | None] = [None]


def parse_date(s):
    return _parse_date(s, _DAYFIRST[0])
from .schema import InvoiceData, LineItemData

LABELS: dict[str, re.Pattern] = {
    "invoice_number": re.compile(r"^(?:invoice|inv|bill)\s*(?:no\.?|number|num|#|id)\s*[:#]?$|^invoice\s*#?$", re.I),
    "invoice_date": re.compile(r"^(?:invoice\s+date|date\s+of\s+issue|issue\s+date|date\s+issued|date)\s*:?$", re.I),
    "due_date": re.compile(r"^(?:due\s+date|payment\s+due|due|pay\s+by)\s*:?$", re.I),
    "vendor_name": re.compile(r"^(?:vendor(?:\s+name)?|supplier(?:\s+name)?|seller|from|company|billed\s+by)\s*:?$", re.I),
    "bill_to": re.compile(r"^(?:bill(?:ed)?\s+to|customer(?:\s+name)?|client|sold\s+to)\s*:?$", re.I),
    "currency": re.compile(r"^currency\s*:?$", re.I),
    "subtotal": re.compile(r"^(?:sub[\s-]?total|net\s+(?:amount|total)|total\s+before\s+tax)\s*:?$", re.I),
    "tax": re.compile(r"^(?:tax|vat|gst|sales\s+tax|tax\s+amount)(?:\s*\(?\d+(?:\.\d+)?\s*%\)?)?\s*:?$", re.I),
    "total": re.compile(r"^(?:grand\s+total|total(?:\s+amount)?|amount\s+due|total\s+due|balance\s+due|invoice\s+total)\s*:?$", re.I),
}
COL_DESC = re.compile(r"^(?:description|item(?:\s+description)?|product|service|details|particulars)$", re.I)
COL_QTY = re.compile(r"^(?:qty|quantity|units|hours|hrs)$", re.I)
COL_UNIT = re.compile(r"^(?:unit\s*price|rate|price|unit\s*cost|price\s*per\s*unit)$", re.I)
COL_AMOUNT = re.compile(r"^(?:amount|line\s*total|total|line\s*amount|ext(?:ended)?\s*price)$", re.I)


def _norm(c: str) -> str:
    return re.sub(r"[\s_]+", " ", c.strip().strip(":")).strip()


def _coerce(field: str, raw: str):
    if field in {"invoice_date", "due_date"}:
        return parse_date(raw)
    if field in {"subtotal", "tax", "total"}:
        return parse_amount(raw)
    if field == "currency":
        return raw.strip().upper()[:3] or None
    return raw.strip() or None


def _key_values(grid: list[list[str]]) -> dict:
    found: dict = {}
    for r, row in enumerate(grid):
        for c, cell in enumerate(row):
            label = _norm(cell)
            if not label or len(label) > 40:
                continue
            for field, pat in LABELS.items():
                if field in found or not pat.match(label):
                    continue
                right = row[c + 1] if c + 1 < len(row) else ""
                if right.strip() and any(p.match(_norm(right)) for p in LABELS.values()):
                    right = ""
                below = grid[r + 1][c] if r + 1 < len(grid) and c < len(grid[r + 1]) else ""
                for raw in (right, below):
                    v = _coerce(field, raw) if raw else None
                    if v not in (None, ""):
                        found[field] = v
                        break
                break
    return found


def _find_header(grid: list[list[str]]):
    for r, row in enumerate(grid):
        cols = {}
        for c, cell in enumerate(row):
            n = _norm(cell)
            if COL_DESC.match(n) and "desc" not in cols:
                cols["desc"] = c
            elif COL_QTY.match(n):
                cols["qty"] = c
            elif COL_UNIT.match(n):
                cols["unit"] = c
            elif COL_AMOUNT.match(n) and "amount" not in cols:
                cols["amount"] = c
        if "desc" in cols and len(cols) >= 2:
            return r, cols, row
    return None


def _items_from_table(grid, start, cols) -> list[LineItemData]:
    items = []
    for row in grid[start:]:
        if not any(x.strip() for x in row):
            if items:
                break
            continue
        desc = row[cols["desc"]].strip() if cols["desc"] < len(row) else ""
        first = next((x for x in row if x.strip()), "")
        if any(LABELS[f].match(_norm(first)) for f in ("subtotal", "tax", "total")) or not desc:
            break
        get = lambda k: parse_amount(row[cols[k]]) if k in cols and cols[k] < len(row) and row[cols[k]].strip() else None
        items.append(LineItemData(description=desc, quantity=get("qty"), unit_price=get("unit"), amount=get("amount")))
    return items


EXPORT_COLS = {
    "invoice_number": re.compile(r"^(?:invoice\s*(?:no|number|num|#|id)\.?|invoice)$", re.I),
    "vendor_name": re.compile(r"^(?:vendor(?:\s*name)?|supplier(?:\s*name)?|seller)$", re.I),
    "invoice_date": re.compile(r"^(?:invoice\s*date|date|issue\s*date)$", re.I),
    "due_date": re.compile(r"^(?:due\s*date)$", re.I),
    "currency": re.compile(r"^(?:currency|ccy)$", re.I),
    "bill_to": re.compile(r"^(?:customer(?:\s*name)?|bill\s*to|client)$", re.I),
    "subtotal": re.compile(r"^(?:sub[\s_-]?total|invoice\s*subtotal)$", re.I),
    "tax": re.compile(r"^(?:tax|vat|tax\s*amount|invoice\s*tax)$", re.I),
    "total": re.compile(r"^(?:invoice\s*total|grand\s*total|total\s*due|invoice\s*amount)$", re.I),
}


def _export_layout(grid, header_row: int, cols: dict, header: list[str]) -> InvoiceData | None:
    inv_cols = {}
    for c, cell in enumerate(header):
        for f, pat in EXPORT_COLS.items():
            if f not in inv_cols and pat.match(_norm(cell).replace("_", " ")):
                inv_cols[f] = c
    if "invoice_number" not in inv_cols and "vendor_name" not in inv_cols:
        return None
    rows = [r for r in grid[header_row + 1:] if any(x.strip() for x in r)]
    if not rows:
        return None
    first = rows[0]
    inv = InvoiceData(method="table-export")
    for f, c in inv_cols.items():
        if c < len(first) and first[c].strip():
            setattr(inv, f, _coerce(f, first[c]))
    inv.line_items = _items_from_table([header] + rows, 1, cols)
    return inv


def extract_from_grids(grids: list[list[list[str]]], text: str) -> InvoiceData:
    inv: InvoiceData | None = None
    _DAYFIRST[0] = guess_dayfirst(text, detect_currency(text))
    for grid in grids:
        hdr = _find_header(grid)
        if hdr:
            r, cols, header = hdr
            inv = _export_layout(grid, r, cols, header)
            if inv is None:
                inv = InvoiceData(method="table-form")
                for k, v in _key_values(grid).items():
                    setattr(inv, k, v)
                inv.line_items = _items_from_table(grid, r + 1, cols)
            break
    if inv is None:
        inv = InvoiceData(method="table-form")
        for grid in grids:
            for k, v in _key_values(grid).items():
                if getattr(inv, k) is None:
                    setattr(inv, k, v)

    # Fill gaps from text heuristics on the rendered grid.
    fallback = extract_from_text(text)
    conf = {}
    for f in ("vendor_name", "invoice_number", "invoice_date", "due_date", "currency",
              "subtotal", "tax", "total", "bill_to"):
        if getattr(inv, f) in (None, ""):
            setattr(inv, f, getattr(fallback, f))
            conf[f] = fallback.confidence.get(f, 0.0)
        else:
            conf[f] = 0.95
    if not inv.line_items:
        inv.line_items = fallback.line_items
    if inv.currency and len(inv.currency) != 3:
        inv.currency = detect_currency(text)
    conf["line_items"] = 0.95 if inv.line_items else 0.0
    if inv.subtotal is not None and inv.line_items:
        s = sum((li.amount or Decimal(0)) for li in inv.line_items)
        if abs(s - inv.subtotal) > Decimal("0.02"):
            conf["line_items"] = 0.6
    inv.confidence = conf
    return inv
