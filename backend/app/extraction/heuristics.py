"""Layout-aware rule-based invoice extraction from plain text.

The text comes from pdfplumber (layout mode), Tesseract OCR, or a rendered
spreadsheet grid, so labels and values usually share a line separated by
runs of spaces ("Invoice No:     INV-1001"), or sit on the next line.
"""
from __future__ import annotations

import re
from decimal import Decimal

from .normalize import DATE_RE, detect_currency, find_amounts, guess_dayfirst, parse_amount
from .normalize import parse_date as _parse_date

_DAYFIRST: list[bool | None] = [None]


def parse_date(s):
    return _parse_date(s, _DAYFIRST[0])
from .schema import InvoiceData, LineItemData

# ------------------------------------------------------------------ labels
INV_NO_LABEL = re.compile(
    r"\b(?:invoice|inv|bill|tax\s+invoice)\s*(?:no|number|num|#|id|ref(?:erence)?)\b\.?\s*[:#.\-]?\s*"
    r"|\b(?:invoice|inv)\s*#\s*"
    r"|\binvoice\s*:\s*(?=[A-Z0-9-]*\d)",
    re.IGNORECASE,
)
INV_NO_VALUE = re.compile(r"#?\s*([A-Z0-9][A-Z0-9\-/_.]*\d[A-Z0-9\-/_.]*|\d[A-Z0-9\-/_.]*)", re.IGNORECASE)

INV_DATE_LABEL = re.compile(
    r"\b(?:invoice\s+date|date\s+of\s+issue|issue\s+date|date\s+issued|issued(?:\s+on)?|billing\s+date|invoice\s+dt|date)\b\s*[:.\-]?",
    re.IGNORECASE,
)
DUE_DATE_LABEL = re.compile(
    r"\b(?:due\s+date|payment\s+due(?:\s+date)?|due\s+on|pay\s+by|due)\b\s*[:.\-]?", re.IGNORECASE
)

SUBTOTAL_LABEL = re.compile(
    r"\b(?:sub[\s\-]?total|net\s+(?:amount|total)|total\s+(?:before|excl\.?|excluding)\s+(?:tax|vat|gst)|amount\s+before\s+tax|total\s+net)\b",
    re.IGNORECASE,
)
TAX_LABEL = re.compile(
    r"\b(?:total\s+)?(?:sales\s+tax|tax(?:\s+amount)?|vat|gst|hst|igst|cgst|sgst)\b(?!\s*(?:id|no|number|reg|i\s?nvoice|invoice))",
    re.IGNORECASE,
)
TOTAL_LABEL = re.compile(
    r"\b(?:grand\s+total|total\s+(?:amount\s+)?due|amount\s+due|balance\s+due|total\s+amount|invoice\s+total|total\s+payable|amount\s+payable|total\s*\(?(?:incl|inc)\.?|total)\b",
    re.IGNORECASE,
)
VENDOR_LABEL = re.compile(
    r"^\s*(?:from|vendor|supplier|seller|sold\s+by|billed\s+by|issued\s+by|company)\s*[:\-]\s*(.+)$",
    re.IGNORECASE,
)
BILL_TO_LABEL = re.compile(
    r"\b(?:bill(?:ed)?\s+to|sold\s+to|customer|invoice\s+to|client)\b\s*[:\-]?\s*(.*)$", re.IGNORECASE
)

ITEM_HEADER = re.compile(r"\b(?:description|item|items|product|service|services|details|particulars)\b", re.IGNORECASE)
ITEM_HEADER_NUM = re.compile(r"\b(?:qty|quantity|units?|hours|hrs|rate|price|unit\s+price|amount|total|cost)\b", re.IGNORECASE)
ITEMS_END = re.compile(
    r"\b(?:sub[\s\-]?total|total|tax|vat|gst|amount\s+due|balance|net\s+amount|notes?|terms|payment)\b",
    re.IGNORECASE,
)
COMPANY_SUFFIX = re.compile(
    r"\b(?:ltd|limited|llc|l\.l\.c|inc|incorporated|corp|corporation|co\.|company|gmbh|plc|pvt|pty|s\.a\.|ag|llp|group|enterprises|traders|solutions|services|industries)\b\.?",
    re.IGNORECASE,
)
NOISE_TOP = re.compile(
    r"^\s*(?:tax\s+)?invoice\b|^\s*(?:page|bill\s+to|ship\s+to|date|due|invoice\s+(?:no|number|#)|tel|phone|email|e-mail|www\.|http|vat|gst|tax\s+id|abn|reg)",
    re.IGNORECASE,
)


def _lines(text: str) -> list[str]:
    return [ln.rstrip() for ln in text.splitlines()]


def _value_after(line: str, m: re.Match) -> str:
    return line[m.end():].strip(" :#.-\t")


def _first_column(s: str) -> str:
    """Cut a value at the next wide gap (another layout column starts there)."""
    return re.split(r"\s{3,}|\t", s.strip(), maxsplit=1)[0].strip()


# ------------------------------------------------------------ field finders
def find_invoice_number(lines: list[str]) -> tuple[str | None, float]:
    for i, line in enumerate(lines):
        for m in INV_NO_LABEL.finditer(line):
            after = line[m.end():]
            same = "" if re.match(r"\s{3,}", after) else _first_column(_value_after(line, m))
            options = [same]
            if i + 1 < len(lines):
                nxt = lines[i + 1]
                # value stacked under the label (column-aligned), or alone on the next line
                options.append(_first_column(nxt[m.start():]) if len(nxt) > m.start() else "")
                if not same:
                    options.append(_first_column(nxt))
            for rest in options:
                vm = INV_NO_VALUE.match(rest or "")
                if vm:
                    val = vm.group(1).strip(".-/")
                    if DATE_RE.fullmatch(val) or not re.search(r"\d", val):
                        continue
                    return val, 0.9 if rest is same else 0.8
    # "INVOICE  INV-2024-0042" style title without a label word
    for line in lines[:15]:
        m = re.search(r"\b([A-Z]{2,5}[-/]\d{2,}[-/]?\d*)\b", line)
        if m and not DATE_RE.search(m.group(1)):
            return m.group(1), 0.5
    return None, 0.0


def _find_labeled_date(lines: list[str], label: re.Pattern, exclude: re.Pattern | None = None):
    for i, line in enumerate(lines):
        for m in label.finditer(line):
            if exclude and exclude.search(line[max(0, m.start() - 12): m.end()]):
                continue
            rest = _value_after(line, m)
            d = parse_date(_first_column(rest)) or parse_date(rest[:40])
            if d is None and i + 1 < len(lines):
                # value on the next line, roughly under the label
                nxt = lines[i + 1]
                seg = nxt[max(0, m.start() - 4): m.start() + 40] if len(nxt) > m.start() else nxt
                d = parse_date(seg) or (parse_date(nxt) if not rest else None)
            if d:
                return d
    return None


def find_dates(lines: list[str]):
    due = _find_labeled_date(lines, DUE_DATE_LABEL)
    inv = _find_labeled_date(lines, INV_DATE_LABEL, exclude=re.compile(r"due|pay\s+by", re.IGNORECASE))
    conf = {"invoice_date": 0.9 if inv else 0.0, "due_date": 0.9 if due else 0.0}
    if inv is None:
        # fall back to the first date in the document that isn't the due date
        for line in lines:
            for m in DATE_RE.finditer(line):
                d = parse_date(m.group(0))
                if d and d != due:
                    return d, due, {**conf, "invoice_date": 0.5}
    return inv, due, conf


def _amount_on_label_line(lines: list[str], i: int, m: re.Match) -> Decimal | None:
    line = lines[i]
    tail = line[m.end():]
    # ignore a percentage such as "VAT (15%)" or "Tax 8.5%"
    tail = re.sub(r"\(?\s*\d+(?:[.,]\d+)?\s*%\s*\)?", " ", tail)
    amts = find_amounts(tail)
    if amts:
        v, _, end = amts[-1]
        after = tail[end:]
        # "... 10969 Berlin": a number followed by words is an address, not an amount
        if re.search(r"[A-Za-z]{4,}", after):
            return None
        return v
    if not tail.strip() and i + 1 < len(lines) and not ITEMS_END.search(lines[i + 1]):
        amts = find_amounts(re.sub(r"\d+(?:[.,]\d+)?\s*%", " ", lines[i + 1]))
        if len(amts) == 1:
            return amts[0][0]
    return None


def find_totals(lines: list[str]):
    subtotal = tax = total = None
    tax_parts: list[Decimal] = []
    total_candidates: list[tuple[int, Decimal, bool]] = []
    for i, line in enumerate(lines):
        if m := SUBTOTAL_LABEL.search(line):
            v = _amount_on_label_line(lines, i, m)
            if v is not None and subtotal is None:
                subtotal = v
            continue
        tm = TAX_LABEL.search(line)
        tot = TOTAL_LABEL.search(line)
        if tm and not (tot and tot.start() < tm.start() and "tax" not in tot.group(0).lower()):
            v = _amount_on_label_line(lines, i, tm)
            if v is not None:
                tax_parts.append(v)
            continue
        if tot:
            v = _amount_on_label_line(lines, i, tot)
            if v is not None:
                strong = bool(re.search(r"grand|due|payable|amount|invoice", tot.group(0), re.IGNORECASE))
                total_candidates.append((i, v, strong))
    if tax_parts:
        tax = sum(tax_parts, Decimal("0"))
    if total_candidates:
        strong = [c for c in total_candidates if c[2]]
        pool = strong or total_candidates
        # Prefer the value consistent with subtotal + tax, else the largest.
        if subtotal is not None:
            expected = subtotal + (tax or Decimal("0"))
            for _, v, _ in pool:
                if abs(v - expected) <= Decimal("0.02"):
                    total = v
                    break
        if total is None:
            total = max(v for _, v, _ in pool)
    conf = {
        "subtotal": 0.85 if subtotal is not None else 0.0,
        "tax": 0.85 if tax is not None else 0.0,
        "total": 0.85 if total is not None else 0.0,
    }
    if subtotal is not None and total is not None and abs(subtotal + (tax or 0) - total) <= Decimal("0.02"):
        conf = {k: 0.97 if v else v for k, v in conf.items()}
    return subtotal, tax, total, conf


def find_vendor(lines: list[str]) -> tuple[str | None, float]:
    for line in lines[:40]:
        if m := VENDOR_LABEL.match(line):
            v = _first_column(m.group(1))
            if v:
                return v, 0.9
    top = [ln for ln in lines[:15] if ln.strip()]
    # Bill-to block lines are the customer, not the vendor.
    stop = next((i for i, ln in enumerate(top) if BILL_TO_LABEL.search(ln)), len(top))
    candidates = []
    for idx, line in enumerate(top[:stop] if stop > 0 else top[:6]):
        for cell in re.split(r"\s{3,}|\t", line.strip()):
            cell = cell.strip()
            if not cell or NOISE_TOP.search(cell) or DATE_RE.search(cell):
                continue
            digits = sum(ch.isdigit() for ch in cell)
            if digits > len(cell) * 0.3 or len(cell) < 3 or "@" in cell or not re.search(r"[A-Za-z]{3}", cell):
                continue
            score = 1.0 - idx * 0.08
            if COMPANY_SUFFIX.search(cell):
                score += 0.5
            if digits or "," in cell:  # street addresses: "12 MG Road, Bengaluru"
                score -= 0.6
            candidates.append((score, cell))
    if candidates:
        score, cell = max(candidates, key=lambda c: c[0])
        return cell.strip(" ,"), 0.75 if score >= 1.0 else 0.55
    return None, 0.0


BILL_TO_WORD = re.compile(r"\b(?:bill(?:ed)?\s+to|sold\s+to|customer|invoice\s+to|client)\b|^\s*to(?=\s*:)", re.IGNORECASE)


def find_bill_to(lines: list[str]) -> str | None:
    for i, line in enumerate(lines[:60]):
        m = BILL_TO_WORD.search(line)
        if not m:
            continue
        after = line[m.end():]
        sep = re.match(r"\s*[:\-]?", after).group(0)
        rest = after[len(sep):]
        gap = re.match(r"\s*", rest).group(0)
        # same-line value only if it isn't the start of another column
        val = "" if len(gap) >= 3 or not rest.strip() else _first_column(rest)
        if not val:
            col = m.start()
            for nxt in lines[i + 1 : i + 3]:
                if len(nxt) <= col or (col > 0 and nxt[col - 1] != " "):
                    continue
                val = _first_column(nxt[col:])
                if val:
                    break
        if val and not DATE_RE.search(val) and not re.match(r"(?:invoice|date|due|description|item|particulars)\b", val, re.IGNORECASE):
            return val
    return None


# ------------------------------------------------------------- line items
_ITEM_LINE = re.compile(r"^(?P<desc>.*?[A-Za-z].*?)\s{2,}(?P<nums>[\d\s,.$€£৳₹()%x×-]+)$")


def _split_item(line: str) -> LineItemData | None:
    stripped = line.strip()
    m = _ITEM_LINE.match(stripped)
    if not m:
        return None
    desc = re.sub(r"^\d{1,3}[.)]?\s+(?=\S)", "", m.group("desc")).strip(" -|")
    desc = re.split(r"\s{3,}", desc)[0] if re.search(r"\s{3,}\S+\s*$", desc) and len(desc) > 60 else desc
    nums_txt = re.sub(r"\d+(?:\.\d+)?\s*%", " ", m.group("nums"))
    nums = [parse_amount(t) for t in re.findall(r"\(?-?[\d,]*\d(?:\.\d+)?\)?", nums_txt)]
    nums = [n for n in nums if n is not None]
    # description column may itself end in a number-ish SKU: keep only trailing 1-4 values
    nums = nums[-4:]
    if not nums or not desc:
        return None
    qty = unit = amount = None
    if len(nums) >= 3:
        qty, unit, amount = nums[-3], nums[-2], nums[-1]
        if len(nums) == 4 and abs(nums[0] * nums[1] - nums[3]) <= Decimal("0.05"):
            qty, unit = nums[0], nums[1]  # qty, price, tax%, amount layouts
    elif len(nums) == 2:
        a, b = nums
        if a != 0 and a == a.to_integral_value() and a <= 10000 and b >= a:
            qty, amount = a, b
            unit = (b / a).quantize(Decimal("0.01"))
        else:
            unit, amount, qty = a, b, Decimal("1")
    else:
        amount = nums[0]
    return LineItemData(description=desc, quantity=qty, unit_price=unit, amount=amount)


def find_line_items(lines: list[str]) -> list[LineItemData]:
    start = None
    for i, line in enumerate(lines):
        if ITEM_HEADER.search(line) and len(ITEM_HEADER_NUM.findall(line)) >= 1 and not SUBTOTAL_LABEL.search(line):
            start = i + 1
            break
    if start is None:
        return []
    items: list[LineItemData] = []
    for line in lines[start:]:
        if not line.strip():
            continue
        if ITEMS_END.search(line) and (SUBTOTAL_LABEL.search(line) or TOTAL_LABEL.search(line) or TAX_LABEL.search(line)) and not _looks_like_item(line):
            break
        if re.match(r"^\s*[-=_]{3,}\s*$", line):
            continue
        item = _split_item(line)
        if item:
            items.append(item)
        elif items and len(line.strip()) < 45 and not re.search(r"\s{3,}", line.strip()):
            # wrapped description continues on the next line
            items[-1].description = f"{items[-1].description} {line.strip()}"
        elif items:
            break
    return items


def _looks_like_item(line: str) -> bool:
    """A row like 'Total Care Package   1   500.00  500.00' is an item, not a total."""
    return len(find_amounts(line)) >= 3 and not re.match(r"^\s*(?:sub)?total\b", line, re.IGNORECASE)


# ---------------------------------------------------------------- entry
def extract_from_text(text: str) -> InvoiceData:
    lines = _lines(text)
    inv = InvoiceData(method="heuristic")
    inv.currency = detect_currency(text)
    _DAYFIRST[0] = guess_dayfirst(text, inv.currency)
    inv.invoice_number, c_no = find_invoice_number(lines)
    inv.invoice_date, inv.due_date, c_dates = find_dates(lines)
    inv.subtotal, inv.tax, inv.total, c_tot = find_totals(lines)
    inv.vendor_name, c_vendor = find_vendor(lines)
    inv.bill_to = find_bill_to(lines)
    inv.line_items = find_line_items(lines)
    inv.confidence = {
        "invoice_number": c_no,
        "vendor_name": c_vendor,
        "currency": 0.8 if inv.currency else 0.0,
        "bill_to": 0.6 if inv.bill_to else 0.0,
        "line_items": _line_items_confidence(inv),
        **c_dates,
        **c_tot,
    }
    return inv


def _line_items_confidence(inv: InvoiceData) -> float:
    if not inv.line_items:
        return 0.0
    amounts = [li.amount for li in inv.line_items if li.amount is not None]
    if inv.subtotal is not None and amounts and abs(sum(amounts) - inv.subtotal) <= Decimal("0.02"):
        return 0.95
    return 0.6
