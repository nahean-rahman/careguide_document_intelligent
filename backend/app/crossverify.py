"""Cross verification: check an invoice against other records of the same invoice.

Care Guide's staff verify invoices against other documents: PDF against PDF (for example an
invoice against its purchase order or a supplier statement) and PDF against Excel (an
invoice against a ledger or an export). Documents uploaded with the role "reference" are
those other records. A reference is either

* a single document (PDF, scan, image, spreadsheet) describing one invoice, extracted the
  same way as an invoice, or
* a ledger: a spreadsheet with one row per invoice (invoice number, vendor, date, total).

Records are paired by normalised invoice number (with a vendor sanity check). Each pair is
compared field by field and, when both sides have them, line by line. Differences in money
fields are errors; other differences are warnings. A ledger is also reconciled the other
way round: rows without an uploaded invoice ("missing invoice") and invoices that are not
in the ledger.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from rapidfuzz import fuzz

from .extraction.normalize import normalize_invoice_number, parse_amount
from .extraction.normalize import parse_date as _parse_date

MONEY = ("subtotal", "tax", "total")
FIELD_LABELS = {"vendor_name": "vendor", "invoice_date": "invoice date", "due_date": "due date",
                "currency": "currency", "subtotal": "subtotal", "tax": "tax", "total": "total"}
TOLERANCE = Decimal("0.01")


@dataclass
class Record:
    """One side of a comparison: an extracted invoice or a ledger row."""
    kind: str  # "document" | "ledger"
    document_id: Any
    filename: str
    vendor_name: str | None = None
    invoice_number: str | None = None
    invoice_date: date | None = None
    due_date: date | None = None
    currency: str | None = None
    subtotal: Decimal | None = None
    tax: Decimal | None = None
    total: Decimal | None = None
    line_items: list[dict] = field(default_factory=list)  # {description, quantity, unit_price, amount}
    ledger_row: int | None = None


def invoice_key(number: str | None) -> str | None:
    """Normalised invoice number used to pair records ("INV-2024/001" == "inv 2024 001")."""
    k = normalize_invoice_number(number)
    return k or None


def vendor_key(v: str | None) -> str:
    v = (v or "").lower()
    v = re.sub(r"\b(ltd|limited|llc|inc|corp|co|company|gmbh|plc|pvt|the)\b\.?", " ", v)
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", v)).strip()


def same_vendor(a: str | None, b: str | None) -> bool | None:
    """True / False when both are known, None when either is missing."""
    ka, kb = vendor_key(a), vendor_key(b)
    if not ka or not kb:
        return None
    return fuzz.token_set_ratio(ka, kb) >= 85


def is_counterpart(a: Record, b: Record) -> bool:
    """Same invoice number, and not clearly different vendors."""
    ka, kb = invoice_key(a.invoice_number), invoice_key(b.invoice_number)
    if not ka or ka != kb:
        return False
    return same_vendor(a.vendor_name, b.vendor_name) is not False


def _fmt(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, Decimal):
        return f"{v:.2f}"
    return str(v)


def _money_eq(a: Decimal | None, b: Decimal | None) -> bool:
    return abs(Decimal(a) - Decimal(b)) <= TOLERANCE


def _num(v) -> Decimal | None:
    if v is None or v == "":
        return None
    return v if isinstance(v, Decimal) else Decimal(str(v))


def compare_line_items(mine: list[dict], theirs: list[dict]) -> dict:
    """Pair lines by description similarity, then compare quantity, unit price and amount."""
    unmatched = list(range(len(theirs)))
    mismatched, only_here = [], []
    matched = 0
    for li in mine:
        best, best_score = None, 0.0
        for j in unmatched:
            s = fuzz.token_set_ratio(li["description"].lower(), theirs[j]["description"].lower())
            if s > best_score:
                best, best_score = j, s
        if best is None or best_score < 80:
            only_here.append(li["description"])
            continue
        unmatched.remove(best)
        other = theirs[best]
        diffs = []
        for f in ("quantity", "unit_price", "amount"):
            a, b = _num(li.get(f)), _num(other.get(f))
            if a is not None and b is not None and not _money_eq(a, b):
                diffs.append({"field": f.replace("_", " "), "this": _fmt(a), "other": _fmt(b)})
        if diffs:
            mismatched.append({"description": li["description"], "differences": diffs})
        else:
            matched += 1
    return {"matched": matched, "mismatched": mismatched, "only_here": only_here,
            "only_there": [theirs[j]["description"] for j in unmatched]}


def compare(this: Record, other: Record) -> dict:
    """Field-by-field (and line-by-line) comparison of two records of the same invoice."""
    fields = []
    for f, label in FIELD_LABELS.items():
        a, b = getattr(this, f), getattr(other, f)
        if a in (None, "") or b in (None, ""):
            continue  # nothing to compare: a ledger usually has no tax or due date
        if f == "vendor_name":
            ok = bool(same_vendor(a, b))
        elif f in MONEY:
            ok = _money_eq(a, b)
        elif f == "currency":
            ok = str(a).upper() == str(b).upper()
        else:
            ok = a == b
        fields.append({"field": f, "label": label, "this": _fmt(a), "other": _fmt(b), "ok": ok})
    lines = None
    if this.line_items and other.line_items:
        lines = compare_line_items(this.line_items, other.line_items)
    mismatch = any(not x["ok"] for x in fields) or bool(
        lines and (lines["mismatched"] or lines["only_here"] or lines["only_there"]))
    return {
        "source_kind": other.kind,
        "source_document_id": str(other.document_id),
        "source_filename": other.filename,
        "ledger_row": other.ledger_row,
        "status": "mismatch" if mismatch else "match",
        "fields": fields,
        "line_items": lines,
    }


def describe_source(check: dict) -> str:
    src = check["source_filename"]
    return f"{src} row {check['ledger_row']}" if check.get("ledger_row") else src


def issues_from(checks: list[dict]):
    """Validation issues for the invoice under review: money differences are errors."""
    from .validation import Issue

    out = []
    for c in checks:
        if c["status"] != "mismatch":
            continue
        src = describe_source(c)
        for f in c["fields"]:
            if f["ok"]:
                continue
            sev = "error" if f["field"] in MONEY else "warning"
            out.append(Issue("cross_check_mismatch", sev, f["field"],
                             f"Cross-check: {f['label']} is {f['this']} here but {f['other']} in {src}."))
        li = c.get("line_items") or {}
        n = len(li.get("mismatched", [])) + len(li.get("only_here", [])) + len(li.get("only_there", []))
        if n:
            out.append(Issue("cross_check_line_items", "warning", "line_items",
                             f"Cross-check: {n} line item(s) differ from {src}."))
    return out


# ------------------------------------------------------------------ ledgers
LEDGER_COLS = {
    "invoice_number": re.compile(r"^(?:invoice\s*(?:no|number|num|#|id|ref(?:erence)?)\.?|invoice|inv\s*(?:no|#)\.?|bill\s*(?:no|number))$", re.I),
    "vendor_name": re.compile(r"^(?:vendor(?:\s*name)?|supplier(?:\s*name)?|seller|payee|party)$", re.I),
    "invoice_date": re.compile(r"^(?:invoice\s*date|date|issue\s*date|bill\s*date)$", re.I),
    "due_date": re.compile(r"^(?:due\s*date)$", re.I),
    "currency": re.compile(r"^(?:currency|ccy)$", re.I),
    "subtotal": re.compile(r"^(?:sub[\s_-]?total|net(?:\s*amount)?)$", re.I),
    "tax": re.compile(r"^(?:tax|vat|gst|tax\s*amount)$", re.I),
    "total": re.compile(r"^(?:invoice\s*total|grand\s*total|total(?:\s*amount)?|total\s*due|invoice\s*amount|amount(?:\s*due)?|gross(?:\s*amount)?)$", re.I),
}


def _norm(c: str) -> str:
    return re.sub(r"[\s_]+", " ", (c or "").strip().strip(":")).strip()


def parse_ledger(grids: list[list[list[str]]]) -> list[dict] | None:
    """A sheet with an invoice-number column, an amount column and two or more different
    invoice numbers is a ledger. Returns one entry per row, or None if no sheet looks like one."""
    from .extraction.normalize import guess_dayfirst

    for grid in grids:
        for r, row in enumerate(grid[:20]):
            cols: dict[str, int] = {}
            for c, cell in enumerate(row):
                n = _norm(cell)
                for f, pat in LEDGER_COLS.items():
                    if f not in cols and pat.match(n):
                        cols[f] = c
                        break
            if "invoice_number" not in cols or "total" not in cols:
                continue
            body = [(i, x) for i, x in enumerate(grid[r + 1:], start=r + 2) if any(v.strip() for v in x)]
            get = lambda x, f: x[cols[f]].strip() if f in cols and cols[f] < len(x) else ""  # noqa: E731
            numbers = {invoice_key(get(x, "invoice_number")) for _, x in body} - {None}
            if len(numbers) < 2:
                continue  # one invoice repeated per line item: an export, not a ledger
            dayfirst = guess_dayfirst("\n".join(get(x, "invoice_date") for _, x in body), None)
            entries = []
            for sheet_row, x in body:
                number = get(x, "invoice_number")
                if not invoice_key(number):
                    continue
                entries.append({
                    "row": sheet_row, "invoice_number": number, "vendor_name": get(x, "vendor_name") or None,
                    "invoice_date": _parse_date(get(x, "invoice_date"), dayfirst) if get(x, "invoice_date") else None,
                    "due_date": _parse_date(get(x, "due_date"), dayfirst) if get(x, "due_date") else None,
                    "currency": (get(x, "currency").upper()[:3] or None),
                    "subtotal": parse_amount(get(x, "subtotal")) if get(x, "subtotal") else None,
                    "tax": parse_amount(get(x, "tax")) if get(x, "tax") else None,
                    "total": parse_amount(get(x, "total")) if get(x, "total") else None,
                })
            if len(entries) >= 2:
                return entries
    return None


def reconcile(entries: list[Record], invoices: list[Record]) -> dict:
    """Ledger rows against uploaded invoices: matched, mismatched, missing, and not in the ledger."""
    rows, used = [], set()
    for e in entries:
        hits = [inv for inv in invoices if is_counterpart(e, inv)]
        if not hits:
            rows.append({"row": e.ledger_row, "invoice_number": e.invoice_number, "vendor_name": e.vendor_name,
                         "invoice_date": _fmt(e.invoice_date), "total": _fmt(e.total), "currency": e.currency,
                         "status": "missing", "document_id": None, "filename": None, "differences": []})
            continue
        inv = hits[0]
        used.update(id(h) for h in hits)
        cmp = compare(inv, e)
        diffs = [f for f in cmp["fields"] if not f["ok"]]
        rows.append({"row": e.ledger_row, "invoice_number": e.invoice_number, "vendor_name": e.vendor_name,
                     "invoice_date": _fmt(e.invoice_date), "total": _fmt(e.total), "currency": e.currency,
                     "status": "mismatch" if diffs else "matched", "document_id": str(inv.document_id),
                     "filename": inv.filename, "differences": diffs})
    not_in_ledger = [{"document_id": str(i.document_id), "filename": i.filename, "invoice_number": i.invoice_number,
                      "vendor_name": i.vendor_name, "total": _fmt(i.total)}
                     for i in invoices if id(i) not in used]
    counts = {s: sum(1 for r in rows if r["status"] == s) for s in ("matched", "mismatch", "missing")}
    counts["not_in_ledger"] = len(not_in_ledger)
    return {"summary": counts, "rows": rows, "not_in_ledger": not_in_ledger}
