"""Uploaded-file storage.

Files live on local disk (STORAGE_DIR). With STORE_FILES_IN_DB=true a copy of each upload is
also kept in Postgres, and a file missing from disk is restored from it on first use. That lets
the API run on hosts whose disk is wiped on every restart (such as a free Render instance).
"""
from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from .config import get_settings
from .models import Document, DocumentFile


def save_copy(db: Session, doc: Document, path: Path) -> None:
    if get_settings().store_files_in_db:
        db.add(DocumentFile(document_id=doc.id, data=path.read_bytes()))


def ensure_local_file(db: Session, doc: Document) -> bool:
    """True when doc.storage_path exists on disk, restoring it from the database copy if needed."""
    path = Path(doc.storage_path)
    if path.exists():
        return True
    if not get_settings().store_files_in_db:
        return False
    row = db.get(DocumentFile, doc.parent_id or doc.id)  # a bundle part shares its parent's file
    if row is None:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(row.data)
    return True
