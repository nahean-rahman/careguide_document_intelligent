"""Duplicate detection: identical file hash, or a fuzzy match on the invoice's
vendor + invoice number + total + date (catches re-scans, re-exports and the
same invoice sent as PDF and as a spreadsheet)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from rapidfuzz import fuzz

from .extraction.normalize import normalize_invoice_number

WEIGHTS = {"invoice_number": 0.40, "vendor_name": 0.25, "total": 0.20, "invoice_date": 0.15}


@dataclass
class Candidate:
    document_id: Any
    sha256: str | None
    vendor_name: str | None
    invoice_number: str | None
    total: Decimal | None
    invoice_date: date | None


@dataclass
class DuplicateMatch:
    document_id: Any
    score: float
    reason: str


def _vendor_key(v: str | None) -> str:
    import re

    v = (v or "").lower()
    v = re.sub(r"\b(ltd|limited|llc|inc|corp|co|company|gmbh|plc|pvt|the)\b\.?", " ", v)
    return re.sub(r"[^a-z0-9 ]", " ", v).strip()


def similarity(a: Candidate, b: Candidate) -> tuple[float, list[str]]:
    """Weighted similarity in [0, 1] over the fields both invoices have."""
    score, weight, matched = 0.0, 0.0, []
    na, nb = normalize_invoice_number(a.invoice_number), normalize_invoice_number(b.invoice_number)
    if na and nb:
        s = 1.0 if na == nb else fuzz.ratio(na, nb) / 100 * 0.7  # near-miss numbers count less
        score += WEIGHTS["invoice_number"] * s
        weight += WEIGHTS["invoice_number"]
        if s == 1.0:
            matched.append("invoice number")
    va, vb = _vendor_key(a.vendor_name), _vendor_key(b.vendor_name)
    if va and vb:
        s = fuzz.token_set_ratio(va, vb) / 100
        score += WEIGHTS["vendor_name"] * s
        weight += WEIGHTS["vendor_name"]
        if s >= 0.85:
            matched.append("vendor")
    if a.total is not None and b.total is not None:
        s = 1.0 if abs(a.total - b.total) <= Decimal("0.01") else 0.0
        score += WEIGHTS["total"] * s
        weight += WEIGHTS["total"]
        if s:
            matched.append("total")
    if a.invoice_date and b.invoice_date:
        days = abs((a.invoice_date - b.invoice_date).days)
        s = 1.0 if days == 0 else (0.5 if days <= 3 else 0.0)
        score += WEIGHTS["invoice_date"] * s
        weight += WEIGHTS["invoice_date"]
        if s == 1.0:
            matched.append("date")
    # Same number, amount and date is a duplicate even if the vendor name was OCR'd differently.
    if {"invoice number", "total", "date"} <= set(matched):
        return max(0.9, score / weight), matched
    # Require evidence from at least 3 of the 4 fields so sparse records can't match on one field.
    if weight < 0.6 or len(matched) < 2:
        return 0.0, matched
    return score / weight * min(1.0, weight / 0.85), matched


def find_duplicate(new: Candidate, existing: list[Candidate], threshold: float = 0.85) -> DuplicateMatch | None:
    best: DuplicateMatch | None = None
    for other in existing:
        if other.document_id == new.document_id:
            continue
        if new.sha256 and other.sha256 == new.sha256:
            return DuplicateMatch(other.document_id, 1.0, "identical file (same SHA-256)")
        s, matched = similarity(new, other)
        if s >= threshold and (best is None or s > best.score):
            best = DuplicateMatch(other.document_id, round(s, 3), "matching " + ", ".join(matched))
    return best
