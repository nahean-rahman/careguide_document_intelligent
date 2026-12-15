"""Document processing pipeline, run by the RQ worker (or inline in sync mode).

parse -> extract -> validate -> duplicate check -> embed -> persist
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import storage
from .db import SessionLocal
from .duplicates import Candidate, find_duplicate
from .embeddings import embed_text
from .config import get_settings
from .extraction.extractor import extract_invoice
from .extraction.schema import InvoiceData, LineItemData
from .ingestion.parsers import parse_file
from .models import Correction, Document, DocumentStatus, Invoice, LineItem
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


def _candidates(db: Session, doc: Document) -> list[Candidate]:
    """Documents uploaded before this one: the earliest copy is the original, later copies are duplicates."""
    rows = db.execute(
        select(Document.id, Document.sha256, Invoice.vendor_name, Invoice.invoice_number, Invoice.total,
               Invoice.invoice_date)
        .join(Invoice, Invoice.document_id == Document.id, isouter=True)
        .where(Document.id != doc.id, Document.created_at < doc.created_at)
        .order_by(Document.created_at)
    ).all()
    return [Candidate(*r) for r in rows]


def apply_checks(db: Session, doc: Document, inv: Invoice) -> None:
    """(Re)compute validation, duplicate status, search text and embedding for an invoice."""
    data = invoice_to_data(inv)
    issues = validate_invoice(data)
    match = find_duplicate(
        Candidate(doc.id, doc.sha256, data.vendor_name, data.invoice_number, data.total, data.invoice_date),
        _candidates(db, doc), threshold=get_settings().duplicate_threshold,
    )
    if match and match.document_id == inv.duplicate_dismissed_of:
        match = None  # a reviewer confirmed this is not a duplicate of that document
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


def friendly_error(exc: Exception, doc: Document) -> str:
    """A message a reviewer can act on, without server paths or stack details."""
    name = type(exc).__name__
    kind = {"pdf": "PDF", "image": "image", "xlsx": "Excel workbook", "csv": "CSV file"}.get(doc.file_type, "file")
    if name in {"UnidentifiedImageError", "PDFSyntaxError", "PdfminerException", "PDFPageCountError", "BadZipFile",
                "InvalidFileException", "PSEOF", "DecompressionBombError"}:
        article = "an" if kind[0] in "aeiou" else "a"
        return f"The file could not be opened as {article} {kind}. It may be corrupt, password-protected or mislabelled."
    if name == "TesseractError":
        return "OCR failed on this file. Try a clearer scan."
    msg = str(exc).replace(doc.storage_path, doc.filename)
    return f"Processing failed ({name}): {msg[:300]}"


def process_document(document_id: str) -> dict:
    db = SessionLocal()
    try:
        doc = db.get(Document, uuid.UUID(str(document_id)))
        if doc is None:
            raise ValueError(f"document {document_id} not found")
        doc.status, doc.error = DocumentStatus.PROCESSING, None
        db.commit()
        try:
            storage.ensure_local_file(db, doc)
            parsed = parse_file(doc.storage_path, doc.file_type)
            doc.raw_text, doc.parse_method, doc.page_count = parsed.text, parsed.method, parsed.page_count
            data = extract_invoice(parsed)

            inv = doc.invoice
            if inv is None:
                inv = Invoice(document_id=doc.id)
                db.add(inv)
            else:
                # Reprocess: overwrite the extraction in place so the correction history is kept,
                # and record the re-run in that history.
                db.add(Correction(invoice_id=inv.id, field="reprocessed", old_value=None, new_value=True,
                                  corrected_by="system", note="Extraction re-run; earlier corrections replaced"))
                inv.line_items.clear()
                db.flush()
            for f in ("vendor_name", "invoice_number", "invoice_date", "due_date", "currency",
                      "subtotal", "tax", "total", "bill_to"):
                setattr(inv, f, getattr(data, f))
            inv.confidence, inv.extraction_method, inv.reviewed = data.confidence, data.method, False
            inv.line_items.extend(
                LineItem(position=i, description=li.description, quantity=li.quantity,
                         unit_price=li.unit_price, amount=li.amount)
                for i, li in enumerate(data.line_items)
            )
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
            doc.status, doc.error = DocumentStatus.FAILED, friendly_error(exc, doc)
            db.commit()
            logger.exception("processing failed for %s", document_id)
            raise
    finally:
        db.close()
