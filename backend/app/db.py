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
        for ddl in (
            "ALTER TABLE invoices ADD COLUMN IF NOT EXISTS duplicate_dismissed_of uuid",
            "ALTER TABLE invoices ADD COLUMN IF NOT EXISTS invoice_key varchar(128)",
            "ALTER TABLE invoices ADD COLUMN IF NOT EXISTS cross_checks jsonb DEFAULT '[]'::jsonb",
            "CREATE INDEX IF NOT EXISTS ix_invoices_invoice_key ON invoices (invoice_key)",
            "ALTER TABLE documents ADD COLUMN IF NOT EXISTS role varchar(16) NOT NULL DEFAULT 'invoice'",
            "ALTER TABLE documents ADD COLUMN IF NOT EXISTS kind varchar(16) NOT NULL DEFAULT 'invoice'",
            "ALTER TABLE documents ADD COLUMN IF NOT EXISTS parent_id uuid REFERENCES documents(id) ON DELETE CASCADE",
            "ALTER TABLE documents ADD COLUMN IF NOT EXISTS page_start integer",
            "ALTER TABLE documents ADD COLUMN IF NOT EXISTS page_end integer",
            "ALTER TABLE documents ADD COLUMN IF NOT EXISTS pages_done integer",
            "ALTER TABLE documents ADD COLUMN IF NOT EXISTS processing_ms integer",
            "CREATE INDEX IF NOT EXISTS ix_documents_role ON documents (role)",
            "CREATE INDEX IF NOT EXISTS ix_documents_parent_id ON documents (parent_id)",
        ):
            conn.execute(text(ddl))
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
