"""Split a PDF that holds several invoices (a scanned batch, a monthly bundle) into one page
range per invoice.

A page starts a new invoice when it carries a labelled invoice number ("Invoice No: ...")
that differs from the current invoice's. Pages without one (continuation pages, terms,
remittance slips) belong to the invoice before them. A multi-page invoice that repeats its
number on every page stays in one piece.
"""
from __future__ import annotations

from ..extraction.heuristics import _lines, find_invoice_number
from ..extraction.normalize import normalize_invoice_number


def page_invoice_key(text: str) -> str | None:
    number, confidence = find_invoice_number(_lines(text)[:60])
    if number and confidence >= 0.8:  # only labelled numbers, not the loose title pattern
        return normalize_invoice_number(number) or None
    return None


def split_invoices(page_texts: list[str]) -> list[tuple[int, int]] | None:
    """1-based inclusive page ranges, one per invoice; None when the PDF is a single invoice."""
    ranges: list[list[int]] = []
    current: str | None = None
    for i, text in enumerate(page_texts, start=1):
        key = page_invoice_key(text)
        if not ranges:
            ranges.append([i, i])
            current = key
        elif key and current and key != current:
            ranges.append([i, i])
            current = key
        else:
            ranges[-1][1] = i
            current = current or key
    return [tuple(r) for r in ranges] if len(ranges) >= 2 else None
