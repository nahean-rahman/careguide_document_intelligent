"""Document processing pipeline, run by the RQ worker (or inline in sync mode).

parse -> extract -> validate -> duplicate check -> embed -> persist
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import SessionLocal
from .duplicates import Candidate, find_duplicate
from .embeddings import embed_text
from .config import get_settings
from .extraction.extractor import extract_invoice
from .extraction.schema import InvoiceData, LineItemData
from .ingestion.parsers import parse_file
from .models import Document, DocumentStatus, Invoice, LineItem
from .validation import has_errors, validate_invoice

logger = logging.getLogger(__name__)


def build_search_text(inv: Invoice | InvoiceData, raw_text: str | None, filename: str | None = None) -> str:
    items = " ; ".join(li.description for li in inv.line_items)
    parts = [
        f"Invoice {inv.invoice_number or ''} from {inv.vendor_name or 'unknown vendor'}",
        f"billed to {inv.bill_to}" if inv.bill_to else "",
        f"dated {inv.invoice_date}" if inv.invoice_date else "",
        f"total {inv.total} {inv.currency or ''}" if inv.total is not None else "",
        f"items: {items}" if items else "",
        filename or "",
        (raw_text or "")[:4000],
    ]
    return "\n".join(p for p in parts if p)


def _qty(q):
    """Numeric(14,3) comes back as 2.000; present whole quantities as 2."""
    if q is not None and q == q.to_integral_value():
        return q.quantize(1)
    return q.normalize() if q is not None else None


def invoice_to_data(inv: Invoice) -> InvoiceData:
    return InvoiceData(
        vendor_name=inv.vendor_name, invoice_number=inv.invoice_number, invoice_date=inv.invoice_date,
        due_date=inv.due_date, currency=inv.currency, subtotal=inv.subtotal, tax=inv.tax, total=inv.total,
        bill_to=inv.bill_to,
        line_items=[LineItemData(li.description, _qty(li.quantity), li.unit_price, li.amount) for li in inv.line_items],
        confidence=dict(inv.confidence or {}), method=inv.extraction_method or "",
    )


def _candidates(db: Session, exclude: uuid.UUID) -> list[Candidate]:
    rows = db.execute(
        select(Document.id, Document.sha256, Invoice.vendor_name, Invoice.invoice_number, Invoice.total,
               Invoice.invoice_date)
        .join(Invoice, Invoice.document_id == Document.id, isouter=True)
        .where(Document.id != exclude)
    ).all()
    return [Candidate(*r) for r in rows]


def apply_checks(db: Session, doc: Document, inv: Invoice) -> None:
    """(Re)compute validation, duplicate status, search text and embedding for an invoice."""
    data = invoice_to_data(inv)
    issues = validate_invoice(data)
    match = find_duplicate(
        Candidate(doc.id, doc.sha256, data.vendor_name, data.invoice_number, data.total, data.invoice_date),
        _candidates(db, doc.id), threshold=get_settings().duplicate_threshold,
    )
    if match:
        inv.duplicate_of_id, inv.duplicate_score, inv.duplicate_reason = match.document_id, match.score, match.reason
        issues.append(_dup_issue(match))
    else:
        inv.duplicate_of_id = inv.duplicate_score = inv.duplicate_reason = None
    inv.validation_issues = [i.to_json() for i in issues]
    inv.is_valid = not has_errors(issues)
    inv.search_text = build_search_text(inv, doc.raw_text, doc.filename)
    inv.embedding = embed_text(inv.search_text)


def _dup_issue(match):
    from .validation import Issue

    return Issue("possible_duplicate", "error", None,
                 f"Possible duplicate of document {match.document_id} ({match.reason}, score {match.score:.2f}).")


def process_document(document_id: str) -> dict:
    db = SessionLocal()
    try:
        doc = db.get(Document, uuid.UUID(str(document_id)))
        if doc is None:
            raise ValueError(f"document {document_id} not found")
        doc.status, doc.error = DocumentStatus.PROCESSING, None
        db.commit()
        try:
            parsed = parse_file(doc.storage_path, doc.file_type)
            doc.raw_text, doc.parse_method, doc.page_count = parsed.text, parsed.method, parsed.page_count
            data = extract_invoice(parsed)

            if doc.invoice is not None:  # reprocess: replace previous extraction
                db.delete(doc.invoice)
                db.flush()
            inv = Invoice(
                document_id=doc.id, vendor_name=data.vendor_name, invoice_number=data.invoice_number,
                invoice_date=data.invoice_date, due_date=data.due_date, currency=data.currency,
                subtotal=data.subtotal, tax=data.tax, total=data.total, bill_to=data.bill_to,
                confidence=data.confidence, extraction_method=data.method,
                line_items=[LineItem(position=i, description=li.description, quantity=li.quantity,
                                     unit_price=li.unit_price, amount=li.amount)
                            for i, li in enumerate(data.line_items)],
            )
            db.add(inv)
            db.flush()
            doc.invoice = inv
            apply_checks(db, doc, inv)
            doc.status = DocumentStatus.PROCESSED if inv.is_valid else DocumentStatus.NEEDS_REVIEW
            doc.processed_at = datetime.now(timezone.utc)
            db.commit()
            logger.info("processed %s -> %s", doc.id, doc.status)
            return {"document_id": str(doc.id), "status": doc.status}
        except Exception as exc:
            db.rollback()
            doc = db.get(Document, uuid.UUID(str(document_id)))
            doc.status, doc.error = DocumentStatus.FAILED, f"{type(exc).__name__}: {exc}"
            db.commit()
            logger.exception("processing failed for %s", document_id)
            raise
    finally:
        db.close()
