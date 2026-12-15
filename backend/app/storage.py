"""Uploaded-file storage.

Files live on local disk (STORAGE_DIR). With STORE_FILES_IN_DB=true a copy of each upload is
also kept in Postgres, in 1 MB rows, and a file missing from disk is restored from it on first use.
That lets the API run on hosts whose disk is wiped on every restart (such as a free Render instance).
"""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import Document, DocumentFile, DocumentFilePart

CHUNK = 1024 * 1024


def save_copy(db: Session, doc: Document, path: Path) -> None:
    if not get_settings().store_files_in_db:
        return
    with path.open("rb") as f:
        n = 0
        while chunk := f.read(CHUNK):
            db.add(DocumentFilePart(document_id=doc.id, part=n, data=chunk))
            db.flush()  # one INSERT per piece, never a statement holding the whole file
            n += 1


def ensure_local_file(db: Session, doc: Document) -> bool:
    """True when doc.storage_path exists on disk, restoring it from the database copy if needed."""
    path = Path(doc.storage_path)
    if path.exists():
        return True
    if not get_settings().store_files_in_db:
        return False
    owner = doc.parent_id or doc.id  # a bundle part shares its parent's file
    parts = db.execute(select(DocumentFilePart.part).where(DocumentFilePart.document_id == owner)
                       .order_by(DocumentFilePart.part)).scalars().all()
    path.parent.mkdir(parents=True, exist_ok=True)
    if parts:
        tmp = path.with_suffix(path.suffix + ".part")
        with tmp.open("wb") as f:
            for n in parts:  # one piece in memory at a time
                f.write(db.execute(select(DocumentFilePart.data).where(
                    DocumentFilePart.document_id == owner, DocumentFilePart.part == n)).scalar_one())
        tmp.replace(path)
        return True
    row = db.get(DocumentFile, owner)  # copies stored before files were split into pieces
    if row is None:
        return False
    path.write_bytes(row.data)
    return True
