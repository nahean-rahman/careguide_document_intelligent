from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class LineItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    position: int
    description: str
    quantity: Decimal | None
    unit_price: Decimal | None
    amount: Decimal | None


class LineItemIn(BaseModel):
    description: str
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    amount: Decimal | None = None


class InvoiceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    vendor_name: str | None
    invoice_number: str | None
    invoice_date: date | None
    due_date: date | None
    currency: str | None
    subtotal: Decimal | None
    tax: Decimal | None
    total: Decimal | None
    bill_to: str | None
    confidence: dict[str, float]
    extraction_method: str | None
    validation_issues: list[dict[str, Any]]
    is_valid: bool
    duplicate_of_id: UUID | None
    duplicate_score: float | None
    duplicate_reason: str | None
    reviewed: bool
    line_items: list[LineItemOut]
    cross_checks: list[dict[str, Any]] = Field(default_factory=list)
    updated_at: datetime

    @field_validator("cross_checks", mode="before")
    @classmethod
    def _none_is_empty(cls, v):  # NULL on rows created before the column existed
        return v or []


class DocumentSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    filename: str
    file_type: str
    status: str
    job_id: str | None
    error: str | None
    created_at: datetime
    processed_at: datetime | None
    vendor_name: str | None = None
    invoice_number: str | None = None
    total: Decimal | None = None
    currency: str | None = None
    is_valid: bool | None = None
    is_duplicate: bool = False
    issue_count: int = 0
    role: str = "invoice"
    kind: str = "invoice"
    parent_id: UUID | None = None
    page_start: int | None = None
    page_end: int | None = None
    page_count: int | None = None
    pages_done: int | None = None
    processing_ms: int | None = None
    child_count: int = 0
    cross_check_status: str | None = None  # "match" | "mismatch" | None (no reference records)


class ChildOut(BaseModel):
    id: UUID
    filename: str
    status: str
    page_start: int | None
    page_end: int | None
    invoice_number: str | None
    vendor_name: str | None
    total: Decimal | None
    currency: str | None


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    filename: str
    content_type: str | None
    file_type: str
    sha256: str
    size_bytes: int
    status: str
    job_id: str | None
    error: str | None
    parse_method: str | None
    page_count: int | None
    raw_text: str | None
    created_at: datetime
    processed_at: datetime | None
    role: str = "invoice"
    kind: str = "invoice"
    parent_id: UUID | None = None
    page_start: int | None = None
    page_end: int | None = None
    pages_done: int | None = None
    processing_ms: int | None = None
    invoice: InvoiceOut | None
    children: list[ChildOut] = Field(default_factory=list)
    ledger_rows: int | None = None


class UploadResult(BaseModel):
    document_id: UUID
    job_id: str
    filename: str
    status: str


class CorrectionIn(BaseModel):
    """Fields to change; omit a field to leave it unchanged, send null to clear it."""
    fields: dict[str, Any] = Field(default_factory=dict)
    line_items: list[LineItemIn] | None = None
    corrected_by: str = "reviewer"
    note: str | None = None
    # Reviewer decision on a "possible duplicate" flag: true = this is a separate invoice.
    not_duplicate: bool = False


class CorrectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    field: str
    old_value: Any
    new_value: Any
    corrected_by: str
    note: str | None
    created_at: datetime


class JobOut(BaseModel):
    job_id: str
    document_id: UUID | None
    status: str
    rq_status: str | None = None
    error: str | None = None
