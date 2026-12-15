"""Options used by the small hosted demo: files kept in Postgres, in-process jobs, ONNX embeddings."""
import time
from pathlib import Path

import pytest

from tests.test_api import _pdf_bytes, upload


def test_database_url_gets_psycopg_driver():
    from app.config import Settings

    assert Settings(database_url="postgres://u:p@h/db").database_url == "postgresql+psycopg://u:p@h/db"
    assert Settings(database_url="postgresql://u:p@h/db").database_url == "postgresql+psycopg://u:p@h/db"
    assert Settings(database_url="postgresql+psycopg://u@h/db").database_url == "postgresql+psycopg://u@h/db"


def test_file_restored_from_database_after_disk_wipe(client, sample_invoice, tmp_dir, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "store_files_in_db", True)
    data = _pdf_bytes(sample_invoice, tmp_dir)
    doc_id = upload(client, "a.pdf", data)["document_id"]
    path = Path(client.get(f"/api/documents/{doc_id}").json().get("storage_path") or
                next(get_settings().storage_dir.glob(f"{doc_id}_*")))
    path.unlink()  # what a restart on an ephemeral disk does
    r = client.get(f"/api/documents/{doc_id}/file")
    assert r.status_code == 200 and r.content == data
    path.unlink()
    assert client.get(f"/api/documents/{doc_id}/preview").status_code == 200
    path.unlink()
    assert client.post(f"/api/documents/{doc_id}/reprocess").status_code == 202
    assert client.get(f"/api/documents/{doc_id}").json()["status"] in ("processed", "needs_review")
    assert client.delete(f"/api/documents/{doc_id}").status_code == 204


def test_missing_file_without_database_copy_is_404(client, sample_invoice, tmp_dir):
    from app.config import get_settings

    doc_id = upload(client, "b.pdf", _pdf_bytes(sample_invoice, tmp_dir))["document_id"]
    next(get_settings().storage_dir.glob(f"{doc_id}_*")).unlink()
    assert client.get(f"/api/documents/{doc_id}/file").status_code == 404


def _wait_done(client, doc_id, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        st = client.get(f"/api/documents/{doc_id}").json()["status"]
        if st not in ("queued", "processing"):
            return st
        time.sleep(0.2)
    raise AssertionError("document still processing")


def test_thread_job_mode_processes_in_background(client, sample_invoice, tmp_dir, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "job_mode", "thread")
    res = upload(client, "c.pdf", _pdf_bytes(sample_invoice, tmp_dir))
    assert res["job_id"].startswith("thread-")
    assert _wait_done(client, res["document_id"]) in ("processed", "needs_review")
    job = client.get(f"/api/jobs/{res['job_id']}").json()
    assert job["document_id"] == res["document_id"]


def test_thread_mode_resumes_pending_documents(client, sample_invoice, tmp_dir, monkeypatch):
    from app.config import get_settings
    from app.db import SessionLocal
    from app.jobs import resume_pending_thread_jobs
    from app.models import Document, DocumentStatus

    doc_id = upload(client, "d.pdf", _pdf_bytes(sample_invoice, tmp_dir))["document_id"]
    with SessionLocal() as db:  # simulate a restart that cut the job off
        db.get(Document, __import__("uuid").UUID(doc_id)).status = DocumentStatus.PROCESSING
        db.commit()
    monkeypatch.setattr(get_settings(), "job_mode", "thread")
    assert resume_pending_thread_jobs() == 1
    assert _wait_done(client, doc_id) in ("processed", "needs_review")


@pytest.mark.skipif(not (Path(__file__).parents[1] / "models/all-MiniLM-L6-v2-onnx/model.onnx").exists(),
                    reason="ONNX model not downloaded (see Dockerfile.render)")
def test_onnx_embeddings_are_normalised_and_meaningful(monkeypatch):
    from app import embeddings
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "embedding_backend", "onnx")
    monkeypatch.setattr(get_settings(), "onnx_model_dir", Path(__file__).parents[1] / "models/all-MiniLM-L6-v2-onnx")
    a, b, c = embeddings.embed_texts(["physiotherapy session", "physical therapy visit", "office printer toner"])
    dot = lambda x, y: sum(i * j for i, j in zip(x, y))  # noqa: E731
    assert len(a) == 384 and abs(dot(a, a) - 1) < 1e-4
    assert dot(a, b) > dot(a, c)


def test_database_copy_is_stored_in_pieces(client, sample_invoice, tmp_dir, monkeypatch):
    from sqlalchemy import func, select

    from app import storage
    from app.config import get_settings
    from app.db import SessionLocal
    from app.models import DocumentFilePart

    monkeypatch.setattr(get_settings(), "store_files_in_db", True)
    monkeypatch.setattr(storage, "CHUNK", 1000)
    data = _pdf_bytes(sample_invoice, tmp_dir)
    doc_id = upload(client, "pieces.pdf", data)["document_id"]
    with SessionLocal() as db:
        n = db.scalar(select(func.count()).where(DocumentFilePart.document_id == doc_id))
    assert n == -(-len(data) // 1000) and n > 1
    next(get_settings().storage_dir.glob(f"{doc_id}_*")).unlink()
    r = client.get(f"/api/documents/{doc_id}/file")
    assert r.status_code == 200 and r.content == data
