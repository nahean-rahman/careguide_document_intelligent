"""Value normalisers: money, dates, currencies, invoice numbers."""
from __future__ import annotations

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from dateutil import parser as dateparser

CURRENCY_SYMBOLS = [
    ("A$", "AUD"), ("AU$", "AUD"), ("C$", "CAD"), ("CA$", "CAD"), ("S$", "SGD"), ("US$", "USD"),
    ("€", "EUR"), ("£", "GBP"), ("৳", "BDT"), ("₹", "INR"), ("¥", "JPY"), ("$", "USD"),
]
ISO_CURRENCIES = {
    "USD", "EUR", "GBP", "BDT", "INR", "AUD", "CAD", "SGD", "JPY", "CHF", "CNY", "AED",
    "SAR", "MYR", "NZD", "PKR", "LKR", "NPR", "HKD", "SEK", "NOK", "DKK", "ZAR",
}
CURRENCY_WORDS = {"TK": "BDT", "TAKA": "BDT", "RS": "INR", "RUPEES": "INR", "DOLLARS": "USD", "EUROS": "EUR"}

_AMOUNT_RE = re.compile(r"\(?-?\s*\d[\d,. ']*\d\)?|\(?-?\d\)?")


def parse_amount(s: str | None) -> Decimal | None:
    """Parse '1,234.56', '1.234,56', '$ 1 234.56', '(12.00)' -> Decimal."""
    if s is None:
        return None
    if isinstance(s, (int, float, Decimal)):
        return Decimal(str(s)).quantize(Decimal("0.01"))
    s = str(s).strip()
    neg = s.startswith("(") and s.endswith(")") or s.startswith("-")
    s = re.sub(r"[^\d,.]", "", s)
    if not s or not any(ch.isdigit() for ch in s):
        return None
    last_dot, last_comma = s.rfind("."), s.rfind(",")
    if last_dot >= 0 and last_comma >= 0:
        dec = "." if last_dot > last_comma else ","
    elif last_comma >= 0:
        # "1,234" (thousands) vs "12,50" (decimal comma)
        dec = "," if len(s) - last_comma - 1 in (1, 2) else None
    elif last_dot >= 0:
        # "1.234" with exactly three trailing digits is a thousands separator
        # (EU style) unless the integer part is zero ("0.125").
        three = len(s) - last_dot - 1 == 3
        dec = None if three and (s.count(".") > 1 or s[:last_dot].lstrip("0")) else "."
    else:
        dec = None
    if dec:
        intpart, frac = s[: s.rfind(dec)], s[s.rfind(dec) + 1 :]
        intpart = re.sub(r"[.,]", "", intpart)
        s = f"{intpart}.{frac}"
    else:
        s = re.sub(r"[.,]", "", s)
    try:
        v = Decimal(s).quantize(Decimal("0.01"), ROUND_HALF_UP)
    except InvalidOperation:
        return None
    return -v if neg else v


def find_amounts(line: str) -> list[tuple[Decimal, int, int]]:
    """All money-looking numbers on a line with their (start, end) spans."""
    out = []
    for m in re.finditer(
        r"(?<![\w/.,-])\(?-?(?:\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)\)?(?![\w/-]|[.,]\d)",
        line,
    ):
        txt = m.group(0)
        v = parse_amount(txt)
        if v is not None:
            out.append((v, m.start(), m.end()))
    return out


MONTHS = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
DATE_PATTERNS = [
    r"\d{4}-\d{1,2}-\d{1,2}",
    r"\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}",
    rf"\d{{1,2}}(?:st|nd|rd|th)?\s+{MONTHS},?\s+\d{{4}}",
    rf"{MONTHS}\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}",
    rf"\d{{1,2}}-{MONTHS}-\d{{2,4}}",
]
DATE_RE = re.compile("|".join(f"(?:{p})" for p in DATE_PATTERNS), re.IGNORECASE)


def guess_dayfirst(text: str, currency: str | None = None) -> bool | None:
    """Decide day/month order for the whole document from unambiguous dates."""
    votes = 0
    for m in re.findall(r"\b(\d{1,2})([/.\-])(\d{1,2})[/.\-]\d{2,4}\b", text):
        a, sep, b = int(m[0]), m[1], int(m[2])
        if a > 12 >= b:
            votes += 1
        elif b > 12 >= a:
            votes -= 1
        elif sep == ".":
            votes += 1
    if votes:
        return votes > 0
    if currency:
        return currency != "USD"
    return None


def parse_date(s: str | None, dayfirst: bool | None = None) -> date | None:
    if not s:
        return None
    s = str(s).strip()
    m = DATE_RE.search(s)
    if not m:
        return None
    txt = m.group(0)
    if re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", txt):
        try:
            return date.fromisoformat("-".join(p.zfill(2) for p in txt.split("-")))
        except ValueError:
            return None
    nums = re.fullmatch(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})", txt)
    if nums:
        a, b, _ = (int(x) for x in nums.groups())
        if dayfirst is None:
            # Ambiguous numerics: decide by range; dots imply day-first (EU style).
            dayfirst = a > 12 or ("." in txt) or (a <= 12 and b <= 12 and "-" in txt)
            if b > 12:
                dayfirst = False
    try:
        return dateparser.parse(re.sub(r"\bSept\b", "Sep", txt, flags=re.IGNORECASE), dayfirst=bool(dayfirst), fuzzy=True).date()
    except (ValueError, OverflowError):
        return None


def detect_currency(text: str) -> str | None:
    """Most likely currency from codes/symbols in the text."""
    m = re.search(r"currency\s*[:\-]?\s*([A-Z]{3})\b", text, re.IGNORECASE)
    if m and m.group(1).upper() in ISO_CURRENCIES:
        return m.group(1).upper()
    counts: dict[str, int] = {}
    for code in re.findall(r"\b([A-Z]{3})\b", text):
        if code in ISO_CURRENCIES:
            counts[code] = counts.get(code, 0) + 2
    for word, code in CURRENCY_WORDS.items():
        n = len(re.findall(rf"\b{word}\.?\s*\d", text, re.IGNORECASE))
        if n:
            counts[code] = counts.get(code, 0) + 2 * n
    remaining = text
    for sym, code in CURRENCY_SYMBOLS:
        n = remaining.count(sym)
        if n:
            counts[code] = counts.get(code, 0) + n
            remaining = remaining.replace(sym, " ")
    if not counts:
        return None
    return max(counts.items(), key=lambda kv: kv[1])[0]


def normalize_invoice_number(s: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())
