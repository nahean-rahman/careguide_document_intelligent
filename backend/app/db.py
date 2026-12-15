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
        # Columns and indexes added after the first release (create_all does not alter existing
        # tables). Only missing ones are created: ALTER TABLE takes an exclusive lock even when the
        # column already exists, which deadlocks with queries of a process that started first.
        cols = {(t, c) for t, c in conn.execute(text(
            "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = current_schema()"))}
        idx = set(conn.execute(text(
            "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()")).scalars())
        for table, column, ddl in MIGRATIONS:
            if (table, column) not in cols:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {ddl}"))
        for name, ddl in INDEXES:
            if name not in idx:
                conn.execute(text(f"CREATE INDEX IF NOT EXISTS {name} ON {ddl}"))


MIGRATIONS = [
    ("invoices", "duplicate_dismissed_of", "uuid"),
    ("invoices", "invoice_key", "varchar(128)"),
    ("invoices", "cross_checks", "jsonb DEFAULT '[]'::jsonb"),
    ("documents", "role", "varchar(16) NOT NULL DEFAULT 'invoice'"),
    ("documents", "kind", "varchar(16) NOT NULL DEFAULT 'invoice'"),
    ("documents", "parent_id", "uuid REFERENCES documents(id) ON DELETE CASCADE"),
    ("documents", "page_start", "integer"),
    ("documents", "page_end", "integer"),
    ("documents", "pages_done", "integer"),
    ("documents", "processing_ms", "integer"),
]
INDEXES = [
    ("ix_invoices_invoice_key", "invoices (invoice_key)"),
    ("ix_documents_role", "documents (role)"),
    ("ix_documents_parent_id", "documents (parent_id)"),
    ("ix_invoices_search_tsv", "invoices USING gin (search_tsv)"),
    ("ix_invoices_embedding", "invoices USING hnsw (embedding vector_cosine_ops)"),
]


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
