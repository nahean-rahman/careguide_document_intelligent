"""Background jobs: Redis + RQ by default, or an in-process thread for single-instance hosting."""
from __future__ import annotations

import logging
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

from .config import get_settings

log = logging.getLogger(__name__)
_executor: ThreadPoolExecutor | None = None
_executor_lock = threading.Lock()


def _thread_executor() -> ThreadPoolExecutor:
    global _executor
    with _executor_lock:
        if _executor is None:
            # one worker: documents are processed one at a time, like the single RQ worker
            _executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="doc-job")
    return _executor


def _run_safely(document_id: str) -> None:
    from .pipeline import process_document

    try:
        process_document(document_id)
    except Exception:  # failure is recorded on the document
        log.exception("processing %s failed", document_id)


def resume_pending_thread_jobs() -> int:
    """Thread mode keeps no queue on disk, so on start re-submit what was queued or cut off."""
    from sqlalchemy import select

    from .db import SessionLocal
    from .models import Document, DocumentStatus

    with SessionLocal() as db:
        docs = db.execute(select(Document).where(Document.status.in_(
            [DocumentStatus.QUEUED, DocumentStatus.PROCESSING])).order_by(Document.created_at)).scalars().all()
        ids = []
        for d in docs:
            d.status, d.job_id = DocumentStatus.QUEUED, f"thread-{uuid.uuid4()}"
            ids.append(str(d.id))
        db.commit()  # before submitting, so a finished job is never overwritten back to "queued"
    for doc_id in ids:
        _thread_executor().submit(_run_safely, doc_id)
    return len(ids)


def _queue():
    from redis import Redis
    from rq import Queue

    s = get_settings()
    return Queue(s.queue_name, connection=Redis.from_url(s.redis_url), default_timeout=600)


def enqueue_document(document_id: uuid.UUID) -> str:
    s = get_settings()
    if s.job_mode == "sync":
        from .pipeline import process_document

        job_id = f"sync-{uuid.uuid4()}"
        try:
            process_document(str(document_id))
        except Exception:
            pass  # failure is recorded on the document
        return job_id
    if s.job_mode == "thread":
        _thread_executor().submit(_run_safely, str(document_id))
        return f"thread-{uuid.uuid4()}"
    job = _queue().enqueue("app.pipeline.process_document", str(document_id), job_timeout=600,
                           result_ttl=86400, failure_ttl=86400)
    return job.id


def job_state(job_id: str) -> dict | None:
    if job_id.startswith(("sync-", "thread-")) or get_settings().job_mode in ("sync", "thread"):
        return None
    from rq.exceptions import NoSuchJobError
    from rq.job import Job

    try:
        job = Job.fetch(job_id, connection=_queue().connection)
    except NoSuchJobError:
        return None
    status = job.get_status(refresh=True)
    return {"rq_status": getattr(status, "value", str(status)),
            "enqueued_at": job.enqueued_at.isoformat() if job.enqueued_at else None,
            "ended_at": job.ended_at.isoformat() if job.ended_at else None,
            "error": (job.exc_info or "").strip().splitlines()[-1] if job.exc_info else None}
