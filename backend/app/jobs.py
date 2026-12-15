"""Background job queue (Redis + RQ)."""
from __future__ import annotations

import uuid

from .config import get_settings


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
    job = _queue().enqueue("app.pipeline.process_document", str(document_id), job_timeout=600,
                           result_ttl=86400, failure_ttl=86400)
    return job.id


def job_state(job_id: str) -> dict | None:
    if job_id.startswith("sync-") or get_settings().job_mode == "sync":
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
