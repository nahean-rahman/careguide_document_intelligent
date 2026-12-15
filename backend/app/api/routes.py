from __future__ import annotations

import hashlib
import threading
import time
from collections import defaultdict, deque
import uuid
from decimal import Decimal
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from .. import crossverify, jobs, search, storage
from ..config import get_settings
from ..db import get_db
from ..extraction.normalize import parse_amount, parse_date
from ..extraction.schema import FIELDS, MONEY_FIELDS, DATE_FIELDS
from ..ingestion.parsers import UnsupportedFileType, detect_file_type
from ..models import (Correction, Document, DocumentKind, DocumentRole, DocumentStatus, Invoice, LedgerEntry,
                      LineItem)
from ..pipeline import (apply_checks, ledger_keys, recheck_invoices, record_from_entry, record_from_invoice,
                        status_for)
from ..schemas import (ChildOut, CorrectionIn, CorrectionOut, DocumentOut, DocumentSummary, JobOut, UploadResult)

router = APIRouter(prefix="/api")


def _get_doc(db: Session, document_id: uuid.UUID) -> Document:
    doc = db.execute(
        select(Document).where(Document.id == document_id).options(
            selectinload(Document.invoice).selectinload(Invoice.line_items))
    ).scalar_one_or_none()
    if doc is None:
        raise HTTPException(404, "Document not found")
    return doc


@router.get("/health")
def health(db: Session = Depends(get_db)):
    db.execute(select(1))
    s = get_settings()
    return {"status": "ok", "job_mode": s.job_mode, "llm_provider": s.llm_provider,
            "embedding_backend": s.embedding_backend}


async def _receive(f: UploadFile, limit: int, dest_dir: Path) -> tuple[Path, str, int, bytes]:
    """Stream an upload to a temporary file in chunks, hashing as it goes; stop as soon as it
    exceeds the limit. Large PDFs (hundreds of MB) never sit in memory."""
    tmp = dest_dir / f".upload-{uuid.uuid4().hex}"
    digest, size, head = hashlib.sha256(), 0, b""
    try:
        with open(tmp, "wb") as out:
            while chunk := await f.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"{f.filename} exceeds {limit // (1024 * 1024)} MB")
                if len(head) < 8:
                    head += chunk[:8]
                digest.update(chunk)
                out.write(chunk)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return tmp, digest.hexdigest(), size, head[:8]


_recent: dict[str, deque] = defaultdict(deque)
_recent_lock = threading.Lock()


def upload_rate_limit(request: Request) -> None:
    """A per-client sliding window over upload requests (UPLOAD_RATE_PER_MINUTE), so one visitor
    cannot flood a shared deployment. Behind a proxy the client is the first X-Forwarded-For hop."""
    limit = get_settings().upload_rate_per_minute
    if not limit:
        return
    fwd = request.headers.get("x-forwarded-for", "")
    client = fwd.split(",")[0].strip() or (request.client.host if request.client else "?")
    now = time.monotonic()
    with _recent_lock:
        q = _recent[client]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= limit:
            raise HTTPException(429, f"Too many uploads: at most {limit} a minute. Please wait a moment.",
                                headers={"Retry-After": str(int(60 - (now - q[0])) + 1)})
        q.append(now)


@router.post("/documents", response_model=list[UploadResult], status_code=202)
async def upload_documents(files: list[UploadFile] = File(...),
                           role: str = Form(DocumentRole.INVOICE, pattern="^(invoice|reference)$"),
                           db: Session = Depends(get_db), _limit: None = Depends(upload_rate_limit)):
    """Upload one or more files. Each is stored and queued; returns document + job ids immediately.

    role=invoice (default): invoices to process. role=reference: records to cross-verify invoices
    against (a purchase order, a supplier statement, a ledger or export spreadsheet)."""
    s = get_settings()
    s.storage_dir.mkdir(parents=True, exist_ok=True)
    limit = s.max_upload_mb * 1024 * 1024
    # Receive and check every file before storing any, so a rejected batch leaves nothing half-queued.
    accepted = []
    try:
        for f in files:
            tmp, sha, size, head = await _receive(f, limit, s.storage_dir)
            accepted.append((f, tmp, sha, size))
            if size == 0:
                raise HTTPException(400, f"{f.filename} is empty")
            try:
                ftype = detect_file_type(f.filename or "upload", f.content_type, head)
            except UnsupportedFileType as e:
                raise HTTPException(415, str(e))
            accepted[-1] += (ftype,)
    except BaseException:
        for item in accepted:
            item[1].unlink(missing_ok=True)
        raise
    results = []
    for f, tmp, sha, size, ftype in accepted:
        doc_id = uuid.uuid4()
        safe = Path(f.filename or "upload").name.replace("/", "_").replace("\\", "_") or "upload"
        path = s.storage_dir / f"{doc_id}_{safe}"
        tmp.replace(path)
        doc = Document(id=doc_id, filename=safe, content_type=f.content_type, file_type=ftype, sha256=sha,
                       size_bytes=size, storage_path=str(path.resolve()), status=DocumentStatus.QUEUED, role=role)
        db.add(doc)
        db.flush()
        storage.save_copy(db, doc, path)
        db.commit()
        job_id = jobs.enqueue_document(doc_id)
        db.refresh(doc)
        if doc.job_id is None:
            doc.job_id = job_id
            db.commit()
        results.append(UploadResult(document_id=doc_id, job_id=job_id, filename=safe, status=doc.status))
    return results


def _child_counts(db: Session, ids) -> dict:
    rows = db.execute(select(Document.parent_id, func.count()).where(Document.parent_id.in_(list(ids)))
                      .group_by(Document.parent_id)).all()
    return dict(rows)


@router.get("/documents", response_model=list[DocumentSummary])
def list_documents(status: str | None = None, limit: int = Query(200, le=1000), offset: int = 0,
                   db: Session = Depends(get_db)):
    stmt = select(Document).options(selectinload(Document.invoice)).order_by(Document.created_at.desc())
    if status:
        stmt = stmt.where(Document.status == status)
    out = []
    docs = db.execute(stmt.limit(limit).offset(offset)).scalars().all()
    counts = _child_counts(db, [d.id for d in docs if d.kind == DocumentKind.BUNDLE])
    for d in docs:
        s = DocumentSummary.model_validate(d)
        s.child_count = counts.get(d.id, 0)
        if d.invoice:
            inv = d.invoice
            s.vendor_name, s.invoice_number, s.total, s.currency = inv.vendor_name, inv.invoice_number, inv.total, inv.currency
            s.is_valid, s.is_duplicate = inv.is_valid, inv.duplicate_of_id is not None
            s.issue_count = len(inv.validation_issues or [])
            if inv.cross_checks:
                s.cross_check_status = ("mismatch" if any(c["status"] == "mismatch" for c in inv.cross_checks)
                                        else "match")
        out.append(s)
    return out


@router.get("/documents/{document_id}", response_model=DocumentOut)
def get_document(document_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = _get_doc(db, document_id)
    out = DocumentOut.model_validate(doc)
    if doc.kind == DocumentKind.BUNDLE:
        kids = db.execute(select(Document).where(Document.parent_id == doc.id).options(selectinload(Document.invoice))
                          .order_by(Document.page_start)).scalars().all()
        out.children = [ChildOut(id=k.id, filename=k.filename, status=k.status, page_start=k.page_start,
                                 page_end=k.page_end, invoice_number=k.invoice.invoice_number if k.invoice else None,
                                 vendor_name=k.invoice.vendor_name if k.invoice else None,
                                 total=k.invoice.total if k.invoice else None,
                                 currency=k.invoice.currency if k.invoice else None) for k in kids]
    if doc.kind == DocumentKind.LEDGER:
        out.ledger_rows = db.execute(select(func.count()).where(LedgerEntry.document_id == doc.id)).scalar()
    return out


@router.get("/documents/{document_id}/reconciliation")
def get_reconciliation(document_id: uuid.UUID, db: Session = Depends(get_db)):
    """A reference ledger against the uploaded invoices: matched, mismatched and missing invoices,
    and invoices that are not in the ledger."""
    doc = _get_doc(db, document_id)
    if doc.kind != DocumentKind.LEDGER:
        raise HTTPException(409, "Reconciliation is available for ledger spreadsheets uploaded as reference records")
    entries = db.execute(select(LedgerEntry).where(LedgerEntry.document_id == doc.id)
                         .order_by(LedgerEntry.row)).scalars().all()
    rows = db.execute(select(Document, Invoice).join(Invoice, Invoice.document_id == Document.id)
                      .where(Document.role == DocumentRole.INVOICE).options(selectinload(Invoice.line_items))
                      .order_by(Document.created_at)).all()
    report = crossverify.reconcile([record_from_entry(e, doc.filename) for e in entries],
                                   [record_from_invoice(d, i) for d, i in rows])
    report["ledger"] = {"document_id": str(doc.id), "filename": doc.filename, "rows": len(entries)}
    return report


@router.get("/compare")
def compare_documents(a: uuid.UUID, b: uuid.UUID, db: Session = Depends(get_db)):
    """Compare any two extracted documents field by field and line by line (PDF vs PDF, PDF vs Excel, ...)."""
    da, db_ = _get_doc(db, a), _get_doc(db, b)
    if not da.invoice or not db_.invoice:
        raise HTTPException(409, "Both documents need an extracted invoice")
    return crossverify.compare(record_from_invoice(da, da.invoice), record_from_invoice(db_, db_.invoice))


@router.get("/documents/{document_id}/file")
def get_document_file(document_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = _get_doc(db, document_id)
    if not storage.ensure_local_file(db, doc):
        raise HTTPException(404, "Stored file is missing")
    media_type, disposition = served_type(doc)
    return FileResponse(doc.storage_path, media_type=media_type, filename=doc.filename,
                        content_disposition_type=disposition)


INLINE_IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
                 ".bmp": "image/bmp", ".tif": "image/tiff", ".tiff": "image/tiff"}
DOWNLOADS = {"xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "csv": "text/csv"}


def served_type(doc: Document) -> tuple[str, str]:
    """(media type, inline|attachment) from what the file was detected as. The Content-Type the
    uploader sent is never echoed back: an HTML page uploaded as "invoice.pdf" with type text/html
    would otherwise run as a page on the app's own origin."""
    if doc.file_type == "pdf":
        return "application/pdf", "inline"
    if doc.file_type == "image" and Path(doc.filename).suffix.lower() in INLINE_IMAGES:
        return INLINE_IMAGES[Path(doc.filename).suffix.lower()], "inline"
    if doc.file_type in DOWNLOADS:
        return DOWNLOADS[doc.file_type], "attachment"
    return "application/octet-stream", "attachment"


@router.get("/documents/{document_id}/preview")
def get_document_preview(document_id: uuid.UUID, page: int = Query(1, ge=1), db: Session = Depends(get_db)):
    """PNG rendering of one page (PDF) or the image itself, for the review screen."""
    doc = _get_doc(db, document_id)
    if doc.file_type not in ("pdf", "image"):
        raise HTTPException(415, "Preview is only available for PDFs and images")
    cache = Path(doc.storage_path).with_name(f"{doc.id}_preview_p{page}.png")
    if not cache.exists():
        if not storage.ensure_local_file(db, doc):
            raise HTTPException(404, "Stored file is missing")
        try:
            _render_preview(doc, page, cache)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(422, "Preview not available: the file could not be opened")
    return FileResponse(cache, media_type="image/png")


def _render_preview(doc: Document, page: int, cache: Path) -> None:
    from PIL import Image

    if doc.file_type == "pdf":
        from pdf2image import convert_from_path

        page = (doc.page_start or 1) + page - 1  # a bundle part previews its own pages
        if doc.page_end and page > doc.page_end:
            raise HTTPException(404, "Page out of range")
        pages = convert_from_path(doc.storage_path, dpi=110, first_page=page, last_page=page)
        if not pages:
            raise HTTPException(404, "Page out of range")
        img = pages[0]
    else:
        with Image.open(doc.storage_path) as im:
            im.seek(min(page - 1, getattr(im, "n_frames", 1) - 1))
            img = im.convert("RGB")
            img.thumbnail((1400, 1800))
    img.save(cache, "PNG", optimize=True)


@router.get("/documents/{document_id}/json")
def get_document_json(document_id: uuid.UUID, db: Session = Depends(get_db)):
    """The structured invoice JSON (the extraction output contract)."""
    doc = _get_doc(db, document_id)
    if not doc.invoice:
        raise HTTPException(409, f"Document is {doc.status}; no extraction yet")
    from ..pipeline import invoice_to_data

    data = invoice_to_data(doc.invoice).to_json()
    data["validation"] = {"is_valid": doc.invoice.is_valid, "issues": doc.invoice.validation_issues}
    data["duplicate_of"] = str(doc.invoice.duplicate_of_id) if doc.invoice.duplicate_of_id else None
    data["source"] = {"document_id": str(doc.id), "filename": doc.filename, "parse_method": doc.parse_method}
    return data


def _coerce_field(field: str, value):
    if value in (None, ""):
        return None
    if field in MONEY_FIELDS:
        v = parse_amount(str(value))
        if v is None:
            raise HTTPException(422, f"'{value}' is not a valid amount for {field}")
        return v
    if field in DATE_FIELDS:
        v = parse_date(str(value))
        if v is None:
            raise HTTPException(422, f"'{value}' is not a valid date for {field}")
        return v
    if field == "currency":
        return str(value).strip().upper()
    return str(value).strip()


def _jsonable(v):
    if isinstance(v, Decimal):
        return format(v, "f")
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return v


def _items_json(items) -> list[dict]:
    return [{"description": li.description, "quantity": _jsonable(li.quantity),
             "unit_price": _jsonable(li.unit_price), "amount": _jsonable(li.amount)} for li in items]


@router.patch("/documents/{document_id}/invoice", response_model=DocumentOut)
def correct_invoice(document_id: uuid.UUID, body: CorrectionIn, db: Session = Depends(get_db)):
    """Save reviewer corrections. Every changed field is recorded in the correction history,
    then validation, duplicate check and search index are recomputed."""
    doc = _get_doc(db, document_id)
    inv = doc.invoice
    if inv is None:
        raise HTTPException(409, f"Document is {doc.status}; nothing to correct yet")
    old_key = inv.invoice_key
    unknown = set(body.fields) - set(FIELDS)
    if unknown:
        raise HTTPException(422, f"Unknown fields: {sorted(unknown)}")
    for field, raw in body.fields.items():
        new, old = _coerce_field(field, raw), getattr(inv, field)
        if new != old:
            db.add(Correction(invoice_id=inv.id, field=field, old_value=_jsonable(old), new_value=_jsonable(new),
                              corrected_by=body.corrected_by, note=body.note))
            setattr(inv, field, new)
            conf = dict(inv.confidence or {})
            conf[field] = 1.0
            inv.confidence = conf
    if body.line_items is not None:
        old_items = _items_json(inv.line_items)
        new_items = _items_json(body.line_items)
        if old_items != new_items:
            db.add(Correction(invoice_id=inv.id, field="line_items", old_value=old_items, new_value=new_items,
                              corrected_by=body.corrected_by, note=body.note))
            inv.line_items.clear()
            db.flush()
            for i, li in enumerate(body.line_items):
                inv.line_items.append(LineItem(position=i, description=li.description, quantity=li.quantity,
                                               unit_price=li.unit_price, amount=li.amount))
    if body.not_duplicate:
        if inv.duplicate_of_id is None:
            raise HTTPException(409, "This invoice is not flagged as a possible duplicate")
        db.add(Correction(invoice_id=inv.id, field="duplicate_dismissed", old_value=str(inv.duplicate_of_id),
                          new_value=None, corrected_by=body.corrected_by, note=body.note))
        inv.duplicate_dismissed_of = inv.duplicate_of_id
    elif not body.fields and body.line_items is None:
        db.add(Correction(invoice_id=inv.id, field="approved", old_value=None, new_value=True,
                          corrected_by=body.corrected_by, note=body.note))
    db.flush()
    db.refresh(inv)
    apply_checks(db, doc, inv)
    inv.reviewed = True
    doc.status = status_for(inv)
    db.commit()
    if doc.role == DocumentRole.REFERENCE:
        recheck_invoices(db, {old_key, inv.invoice_key})
        db.commit()
    db.expire_all()
    return _get_doc(db, document_id)


@router.get("/documents/{document_id}/history", response_model=list[CorrectionOut])
def correction_history(document_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = _get_doc(db, document_id)
    if not doc.invoice:
        return []
    return db.execute(select(Correction).where(Correction.invoice_id == doc.invoice.id)
                      .order_by(Correction.created_at.desc(), Correction.id.desc())).scalars().all()


@router.post("/documents/{document_id}/reprocess", response_model=UploadResult, status_code=202)
def reprocess(document_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = _get_doc(db, document_id)
    doc.status, doc.error = DocumentStatus.QUEUED, None
    db.commit()
    job_id = jobs.enqueue_document(doc.id)
    doc = _get_doc(db, document_id)
    doc.job_id = job_id
    db.commit()
    return UploadResult(document_id=doc.id, job_id=job_id, filename=doc.filename, status=doc.status)


@router.delete("/documents/{document_id}", status_code=204)
def delete_document(document_id: uuid.UUID, db: Session = Depends(get_db)):
    doc = _get_doc(db, document_id)
    keys = set()
    if doc.role == DocumentRole.REFERENCE:
        keys = ledger_keys(db, doc.id) | ({doc.invoice.invoice_key} if doc.invoice else set())
    shared = db.execute(select(func.count()).where(Document.storage_path == doc.storage_path,
                                                   Document.id != doc.id,
                                                   or_(Document.parent_id.is_(None), Document.parent_id != doc.id))).scalar()
    if not shared:  # bundle parts share their parent's file
        Path(doc.storage_path).unlink(missing_ok=True)
        for p in Path(doc.storage_path).parent.glob(f"{doc.id}_preview_p*.png"):
            p.unlink(missing_ok=True)
    db.delete(doc)
    db.commit()
    if keys:
        recheck_invoices(db, keys)
        db.commit()


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: str, db: Session = Depends(get_db)):
    doc = db.execute(select(Document).where(Document.job_id == job_id)).scalar_one_or_none()
    state = jobs.job_state(job_id)
    if doc is None and state is None:
        raise HTTPException(404, "Job not found")
    return JobOut(job_id=job_id, document_id=doc.id if doc else None,
                  status=doc.status if doc else (state or {}).get("rq_status", "unknown"),
                  rq_status=(state or {}).get("rq_status"),
                  error=(doc.error if doc and doc.error else (state or {}).get("error")))


@router.get("/search")
def search_invoices(q: str = Query(..., min_length=1), mode: str = Query("hybrid", pattern="^(keyword|semantic|hybrid)$"),
                    limit: int = Query(20, le=100), db: Session = Depends(get_db)):
    fn = {"keyword": search.keyword_search, "semantic": search.semantic_search, "hybrid": search.hybrid_search}[mode]
    return {"query": q, "mode": mode, "results": fn(db, q, limit)}


@router.get("/stats")
def stats(db: Session = Depends(get_db)):
    by_status = dict(db.execute(select(Document.status, func.count()).group_by(Document.status)).all())
    dups = db.execute(select(func.count()).select_from(Invoice).where(Invoice.duplicate_of_id.is_not(None))).scalar()
    return {"documents": sum(by_status.values()), "by_status": by_status, "duplicates": dups}
