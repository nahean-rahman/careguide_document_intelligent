import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api.routes import router
from .config import get_settings
from .db import init_db

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(
        title="CareGuide Document Intelligence API",
        version="1.0.0",
        description="Ingest invoices (PDF, scans, images, Excel, CSV), extract structured fields, "
                    "validate totals, detect duplicates, and search by keyword or meaning.",
    )
    app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in s.cors_origins.split(",") if o.strip()],
                       allow_methods=["*"], allow_headers=["*"])
    app.include_router(router)

    @app.middleware("http")
    async def _security_headers(request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")  # never guess a file's type
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response

    @app.on_event("startup")
    def _startup() -> None:
        init_db()
        if s.embedding_backend != "hash":
            import threading

            from .embeddings import embed_text

            # load the model in the background so the first search isn't slow
            threading.Thread(target=embed_text, args=("warm up",), daemon=True).start()
        if s.job_mode == "thread":
            from .jobs import resume_pending_thread_jobs

            n = resume_pending_thread_jobs()
            if n:
                logging.getLogger(__name__).warning("resumed %d pending document(s)", n)

    return app


app = create_app()
