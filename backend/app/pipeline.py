"""Document processing pipeline, run by the RQ worker (or inline in sync mode).

parse (page by page, with progress) -> [bundle PDF: split into one child document per
invoice, each queued as its own job] -> [reference spreadsheet listing many invoices:
store as a ledger] -> extract -> validate -> duplicate check -> cross verification against
reference records -> embed -> persist
"""
from __future__ import annotations

import hashlib
import logging
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import crossverify, storage
from .db import SessionLocal
from .duplicates import Candidate, find_duplicate
from .embeddings import embed_text
from .config import get_settings
from .extraction.extractor import extract_invoice
from .extraction.schema import InvoiceData, LineItemData
from .ingestion.parsers import ParsedDocument, parse_file
from .ingestion.segment import split_invoices
from .models import (Correction, Document, DocumentKind, DocumentRole, DocumentStatus, Invoice, LedgerEntry,
                     LineItem)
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
        .where(Document.id != doc.id, Document.created_at < doc.created_at,
               Document.role == DocumentRole.INVOICE, Document.kind == DocumentKind.INVOICE)
        .order_by(Document.created_at)
    ).all()
    return [Candidate(*r) for r in rows]


def apply_checks(db: Session, doc: Document, inv: Invoice, reindex: bool = True) -> None:
    """(Re)compute validation, duplicate status, cross verification, search text and embedding."""
    data = invoice_to_data(inv)
    issues = validate_invoice(data)
    inv.invoice_key = crossverify.invoice_key(inv.invoice_number)
    match = None
    if doc.role == DocumentRole.INVOICE:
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
    inv.cross_checks = cross_checks_for(db, doc, inv)
    if doc.role == DocumentRole.INVOICE:
        issues.extend(crossverify.issues_from(inv.cross_checks))
    inv.validation_issues = [i.to_json() for i in issues]
    inv.is_valid = not has_errors(issues)
    if reindex or inv.embedding is None:
        inv.search_text = build_search_text(inv, doc.raw_text, doc.filename)
        inv.embedding = embed_text(inv.search_text)


def status_for(inv: Invoice) -> str:
    if not inv.is_valid:
        return DocumentStatus.NEEDS_REVIEW
    return DocumentStatus.REVIEWED if inv.reviewed else DocumentStatus.PROCESSED


# ---------------------------------------------------------------- cross verification
def record_from_invoice(doc: Document, inv: Invoice) -> crossverify.Record:
    return crossverify.Record(
        kind="document", document_id=doc.id, filename=doc.filename, vendor_name=inv.vendor_name,
        invoice_number=inv.invoice_number, invoice_date=inv.invoice_date, due_date=inv.due_date,
        currency=inv.currency, subtotal=inv.subtotal, tax=inv.tax, total=inv.total,
        line_items=[{"description": li.description, "quantity": li.quantity, "unit_price": li.unit_price,
                     "amount": li.amount} for li in inv.line_items])


def record_from_entry(e: LedgerEntry, filename: str) -> crossverify.Record:
    return crossverify.Record(
        kind="ledger", document_id=e.document_id, filename=filename, vendor_name=e.vendor_name,
        invoice_number=e.invoice_number, invoice_date=e.invoice_date, due_date=e.due_date, currency=e.currency,
        subtotal=e.subtotal, tax=e.tax, total=e.total, ledger_row=e.row)


def cross_checks_for(db: Session, doc: Document, inv: Invoice) -> list[dict]:
    """Compare an invoice with the other-role records of the same invoice number."""
    key = inv.invoice_key
    if not key:
        return []
    this = record_from_invoice(doc, inv)
    other_role = DocumentRole.REFERENCE if doc.role == DocumentRole.INVOICE else DocumentRole.INVOICE
    others: list[crossverify.Record] = []
    rows = db.execute(
        select(Document, Invoice).join(Invoice, Invoice.document_id == Document.id)
        .where(Invoice.invoice_key == key, Document.role == other_role, Document.id != doc.id)
        .order_by(Document.created_at)
    ).all()
    others += [record_from_invoice(d, i) for d, i in rows]
    if doc.role == DocumentRole.INVOICE:
        entries = db.execute(
            select(LedgerEntry, Document.filename).join(Document, Document.id == LedgerEntry.document_id)
            .where(LedgerEntry.invoice_key == key).order_by(Document.created_at, LedgerEntry.row)
        ).all()
        others += [record_from_entry(e, fn) for e, fn in entries]
    return [crossverify.compare(this, o) for o in others if crossverify.is_counterpart(this, o)]


def recheck_invoices(db: Session, keys: set[str | None], exclude_id=None) -> int:
    """Re-run the checks of invoices whose reference records changed (uploaded, corrected, deleted)."""
    keys = {k for k in keys if k}
    if not keys:
        return 0
    rows = db.execute(
        select(Document, Invoice).join(Invoice, Invoice.document_id == Document.id)
        .where(Invoice.invoice_key.in_(keys), Document.role == DocumentRole.INVOICE, Document.id != exclude_id,
               Document.status.in_([DocumentStatus.PROCESSED, DocumentStatus.NEEDS_REVIEW, DocumentStatus.REVIEWED]))
    ).all()
    for d, i in rows:
        apply_checks(db, d, i, reindex=False)
        d.status = status_for(i)
    return len(rows)


def ledger_keys(db: Session, doc_id) -> set[str]:
    return set(db.execute(select(LedgerEntry.invoice_key).where(LedgerEntry.document_id == doc_id)).scalars())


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


def _store_ledger(db: Session, doc: Document, entries: list[dict]) -> set[str]:
    old = ledger_keys(db, doc.id)
    db.query(LedgerEntry).filter(LedgerEntry.document_id == doc.id).delete()
    for e in entries:
        db.add(LedgerEntry(document_id=doc.id, invoice_key=crossverify.invoice_key(e["invoice_number"]), **e))
    doc.kind = DocumentKind.LEDGER
    return old | {crossverify.invoice_key(e["invoice_number"]) for e in entries}


def _split_bundle(db: Session, doc: Document, parsed: ParsedDocument, ranges: list[tuple[int, int]]) -> list:
    """Turn a multi-invoice PDF into child documents (one per page range), each its own job."""
    db.query(Document).filter(Document.parent_id == doc.id).delete()
    stem, ext = Path(doc.filename).stem, Path(doc.filename).suffix
    children = []
    for a, b in ranges:
        idx = range(a - 1, b)
        ocr = sum(1 for k in idx if k in parsed.ocr_pages)
        method = "pdf-text" if ocr == 0 else ("ocr" if ocr == len(idx) else "pdf-mixed")
        label = f"p. {a}" if a == b else f"pp. {a}-{b}"
        child = Document(
            filename=f"{stem} ({label}){ext}", content_type=doc.content_type, file_type=doc.file_type,
            sha256=hashlib.sha256(f"{doc.sha256}:{a}-{b}".encode()).hexdigest(), size_bytes=doc.size_bytes,
            storage_path=doc.storage_path, status=DocumentStatus.QUEUED, role=doc.role, parent_id=doc.id,
            page_start=a, page_end=b, page_count=b - a + 1, parse_method=method,
            raw_text="\n\n".join(parsed.page_texts[a - 1:b]))
        db.add(child)
        children.append(child)
    doc.kind, doc.status = DocumentKind.BUNDLE, DocumentStatus.SPLIT
    return children


def process_document(document_id: str) -> dict:
    from . import jobs

    db = SessionLocal()
    started = time.monotonic()
    try:
        doc = db.get(Document, uuid.UUID(str(document_id)))
        if doc is None:
            raise ValueError(f"document {document_id} not found")
        doc.status, doc.error, doc.pages_done = DocumentStatus.PROCESSING, None, 0
        db.commit()
        try:
            if doc.parent_id and doc.invoice is None and doc.raw_text:
                # first run of a bundle child: its pages were already read when the bundle was split
                parsed = ParsedDocument(text=doc.raw_text, method=doc.parse_method or "pdf-text",
                                        page_count=doc.page_count or 1)
            else:
                storage.ensure_local_file(db, doc)

                def progress(done: int, total: int) -> None:
                    doc.pages_done, doc.page_count = done, total
                    db.commit()

                parsed = parse_file(doc.storage_path, doc.file_type, doc.page_start, doc.page_end,
                                    progress if doc.file_type == "pdf" else None)
            doc.raw_text, doc.parse_method, doc.page_count = parsed.text, parsed.method, parsed.page_count
            doc.pages_done = parsed.page_count

            # A reference spreadsheet that lists many invoices is a ledger.
            if doc.role == DocumentRole.REFERENCE and doc.file_type in ("xlsx", "csv"):
                entries = crossverify.parse_ledger(parsed.grids)
                if entries:
                    keys = _store_ledger(db, doc, entries)
                    if doc.invoice is not None:
                        db.delete(doc.invoice)
                    doc.status = DocumentStatus.PROCESSED
                    _finish(doc, started)
                    db.commit()
                    recheck_invoices(db, keys)
                    db.commit()
                    return {"document_id": str(doc.id), "status": doc.status, "ledger_rows": len(entries)}

            # A PDF holding several invoices is split; each part becomes its own document and job.
            if doc.file_type == "pdf" and doc.parent_id is None and parsed.page_count > 1:
                ranges = split_invoices(parsed.page_texts)
                if ranges:
                    if doc.invoice is not None:
                        db.delete(doc.invoice)
                    children = _split_bundle(db, doc, parsed, ranges)
                    _finish(doc, started)
                    db.commit()
                    for child in children:
                        child.job_id = jobs.enqueue_document(child.id)
                        db.commit()
                    logger.info("split %s into %d invoices", doc.id, len(children))
                    return {"document_id": str(doc.id), "status": doc.status, "children": len(children)}

            data = extract_invoice(parsed)
            inv = doc.invoice
            old_key = inv.invoice_key if inv else None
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
            doc.kind = DocumentKind.INVOICE
            apply_checks(db, doc, inv)
            doc.status = status_for(inv)
            _finish(doc, started)
            db.commit()
            if doc.role == DocumentRole.REFERENCE:
                recheck_invoices(db, {old_key, inv.invoice_key})
                db.commit()
            logger.info("processed %s -> %s", doc.id, doc.status)
            return {"document_id": str(doc.id), "status": doc.status}
        except Exception as exc:
            db.rollback()
            doc = db.get(Document, uuid.UUID(str(document_id)))
            doc.status, doc.error = DocumentStatus.FAILED, friendly_error(exc, doc)
            _finish(doc, started)
            db.commit()
            logger.exception("processing failed for %s", document_id)
            raise
    finally:
        db.close()


def _finish(doc: Document, started: float) -> None:
    doc.processed_at = datetime.now(timezone.utc)
    doc.processing_ms = int((time.monotonic() - started) * 1000)
