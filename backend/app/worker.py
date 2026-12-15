"""RQ worker entry point: `python -m app.worker`."""
import logging

from redis import Redis
from rq import Queue, SimpleWorker

from .config import get_settings
from .db import init_db
from .embeddings import embed_text


def requeue_orphans(queue: Queue) -> int:
    """Re-queue documents left in 'processing' by a worker that died mid-job."""
    from sqlalchemy import select

    from .db import SessionLocal
    from .models import Document, DocumentStatus

    with SessionLocal() as db:
        docs = db.execute(select(Document).where(Document.status == DocumentStatus.PROCESSING)).scalars().all()
        for d in docs:
            job = queue.enqueue("app.pipeline.process_document", str(d.id), job_timeout=600)
            d.status, d.job_id = DocumentStatus.QUEUED, job.id
        db.commit()
        return len(docs)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    s = get_settings()
    init_db()
    embed_text("warm up")  # load the embedding model once, before taking jobs
    conn = Redis.from_url(s.redis_url)
    # SimpleWorker runs jobs in-process: no fork per job, so the embedding model
    # stays loaded (and torch does not deadlock in a forked child).
    queue = Queue(s.queue_name, connection=conn)
    n = requeue_orphans(queue)
    if n:
        logging.getLogger(__name__).warning("re-queued %d orphaned document(s)", n)
    SimpleWorker([queue], connection=conn).work(with_scheduler=False)


if __name__ == "__main__":
    main()
