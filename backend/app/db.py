from collections.abc import Iterator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings


class Base(DeclarativeBase):
    pass


_settings = get_settings()
engine = create_engine(_settings.database_url, pool_pre_ping=True, future=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)


def init_db() -> None:
    """Create the pgvector extension, tables and search indexes (idempotent)."""
    from . import models  # noqa: F401  (register mappers)

    with engine.begin() as conn:
        # Lock first: the API and the worker start together, and two concurrent
        # CREATE EXTENSION IF NOT EXISTS can still collide on a fresh database.
        conn.execute(text("SELECT pg_advisory_xact_lock(424242)"))
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        Base.metadata.create_all(conn)
        # Columns added after the first release (create_all does not alter existing tables).
        conn.execute(text("ALTER TABLE invoices ADD COLUMN IF NOT EXISTS duplicate_dismissed_of uuid"))
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_invoices_search_tsv "
                "ON invoices USING gin (search_tsv)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_invoices_embedding "
                "ON invoices USING hnsw (embedding vector_cosine_ops)"
            )
        )


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
