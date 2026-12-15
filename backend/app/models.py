import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    Boolean,
    LargeBinary,
    Computed,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .config import get_settings
from .db import Base

EMBED_DIM = get_settings().embedding_dim
JSONType = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class DocumentStatus:
    QUEUED = "queued"
    PROCESSING = "processing"
    PROCESSED = "processed"        # extracted and all validations passed
    NEEDS_REVIEW = "needs_review"  # extracted but validation issues / duplicate
    REVIEWED = "reviewed"          # a human saved corrections / approved
    FAILED = "failed"
    SPLIT = "split"  # a multi-invoice PDF, split into one child document per invoice


class DocumentRole:
    INVOICE = "invoice"      # an invoice to process and pay
    REFERENCE = "reference"  # a record to cross-verify invoices against (PO, statement, ledger, export)


class DocumentKind:
    INVOICE = "invoice"  # one invoice (or one reference record of one invoice)
    LEDGER = "ledger"    # a reference spreadsheet listing many invoices
    BUNDLE = "bundle"    # a PDF holding several invoices


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    filename: Mapped[str] = mapped_column(String(512))
    content_type: Mapped[str | None] = mapped_column(String(128))
    file_type: Mapped[str] = mapped_column(String(16))  # pdf | image | xlsx | csv
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    size_bytes: Mapped[int] = mapped_column(Integer)
    storage_path: Mapped[str] = mapped_column(String(1024))
    status: Mapped[str] = mapped_column(String(32), default=DocumentStatus.QUEUED, index=True)
    job_id: Mapped[str | None] = mapped_column(String(64), index=True)
    error: Mapped[str | None] = mapped_column(Text)
    parse_method: Mapped[str | None] = mapped_column(String(32))  # pdf-text | ocr | table
    page_count: Mapped[int | None] = mapped_column(Integer)
    raw_text: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    role: Mapped[str] = mapped_column(String(16), default=DocumentRole.INVOICE, server_default="invoice", index=True)
    kind: Mapped[str] = mapped_column(String(16), default=DocumentKind.INVOICE, server_default="invoice")
    # A document split out of a bundle PDF: the parent and the 1-based page range it covers.
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    page_start: Mapped[int | None] = mapped_column(Integer)
    page_end: Mapped[int | None] = mapped_column(Integer)
    pages_done: Mapped[int | None] = mapped_column(Integer)  # progress while a PDF is being read
    processing_ms: Mapped[int | None] = mapped_column(Integer)

    invoice: Mapped["Invoice | None"] = relationship(
        back_populates="document", uselist=False, cascade="all, delete-orphan",
        foreign_keys="Invoice.document_id",
    )


class DocumentFile(Base):
    """Optional copy of the uploaded bytes (STORE_FILES_IN_DB), for hosts without a persistent disk."""

    __tablename__ = "document_files"

    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True)
    data: Mapped[bytes] = mapped_column(LargeBinary)


class DocumentFilePart(Base):
    """The same copy in 1 MB pieces, one row each, so storing a large upload never needs a large
    statement (a single 30 MB value was enough to run a 256 MB database out of memory)."""

    __tablename__ = "document_file_parts"

    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True)
    part: Mapped[int] = mapped_column(Integer, primary_key=True)
    data: Mapped[bytes] = mapped_column(LargeBinary)


class Invoice(Base):
    __tablename__ = "invoices"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), unique=True, index=True
    )
    vendor_name: Mapped[str | None] = mapped_column(String(512), index=True)
    invoice_number: Mapped[str | None] = mapped_column(String(128), index=True)
    invoice_date: Mapped[date | None] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date)
    currency: Mapped[str | None] = mapped_column(String(8))
    subtotal: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    tax: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    total: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    bill_to: Mapped[str | None] = mapped_column(Text)

    confidence: Mapped[dict] = mapped_column(JSONType, default=dict)
    extraction_method: Mapped[str | None] = mapped_column(String(64))
    validation_issues: Mapped[list] = mapped_column(JSONType, default=list)
    is_valid: Mapped[bool] = mapped_column(Boolean, default=False)

    duplicate_of_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), nullable=True
    )
    duplicate_score: Mapped[float | None] = mapped_column(Float)
    duplicate_reason: Mapped[str | None] = mapped_column(String(256))
    # A reviewer said "not a duplicate" of this document; that match is ignored from then on.
    duplicate_dismissed_of: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    # Normalised invoice number, used to pair records for cross verification.
    invoice_key: Mapped[str | None] = mapped_column(String(128), index=True)
    # Comparisons against reference records of the same invoice (see crossverify.py).
    cross_checks: Mapped[list] = mapped_column(JSONType, default=list)

    search_text: Mapped[str | None] = mapped_column(Text)
    search_tsv = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', coalesce(search_text, ''))", persisted=True)
    )
    embedding = mapped_column(Vector(EMBED_DIM), nullable=True)

    reviewed: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    document: Mapped[Document] = relationship(back_populates="invoice", foreign_keys=[document_id])
    line_items: Mapped[list["LineItem"]] = relationship(
        back_populates="invoice", cascade="all, delete-orphan", order_by="LineItem.position"
    )
    corrections: Mapped[list["Correction"]] = relationship(
        back_populates="invoice", cascade="all, delete-orphan", order_by="Correction.created_at"
    )


class LedgerEntry(Base):
    """One row of a reference ledger spreadsheet."""

    __tablename__ = "ledger_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    row: Mapped[int] = mapped_column(Integer)
    invoice_number: Mapped[str] = mapped_column(String(128))
    invoice_key: Mapped[str] = mapped_column(String(128), index=True)
    vendor_name: Mapped[str | None] = mapped_column(String(512))
    invoice_date: Mapped[date | None] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date)
    currency: Mapped[str | None] = mapped_column(String(8))
    subtotal: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    tax: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    total: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))


class LineItem(Base):
    __tablename__ = "line_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(Text)
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))

    invoice: Mapped[Invoice] = relationship(back_populates="line_items")


class Correction(Base):
    """Audit trail: one row per field a reviewer changed."""

    __tablename__ = "corrections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    field: Mapped[str] = mapped_column(String(64))
    old_value = mapped_column(JSONType, nullable=True)
    new_value = mapped_column(JSONType, nullable=True)
    corrected_by: Mapped[str] = mapped_column(String(128), default="reviewer")
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    invoice: Mapped[Invoice] = relationship(back_populates="corrections")
