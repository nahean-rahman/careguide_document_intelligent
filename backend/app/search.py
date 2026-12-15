"""Keyword (Postgres full-text) and semantic (pgvector) search over invoices."""
from __future__ import annotations

from sqlalchemy import bindparam, case, func, literal_column, or_, select
from sqlalchemy.orm import Session

from .embeddings import embed_text
from .models import Document, Invoice

RRF_K = 60


def _row(doc: Document, inv: Invoice, score: float, snippet: str | None = None) -> dict:
    return {
        "document_id": str(doc.id), "filename": doc.filename, "status": doc.status,
        "vendor_name": inv.vendor_name, "invoice_number": inv.invoice_number,
        "invoice_date": inv.invoice_date.isoformat() if inv.invoice_date else None,
        "total": str(inv.total) if inv.total is not None else None, "currency": inv.currency,
        "score": round(float(score), 4), "snippet": snippet,
    }


def keyword_search(db: Session, q: str, limit: int = 20) -> list[dict]:
    tsq = func.websearch_to_tsquery("english", q)
    rank = func.ts_rank_cd(Invoice.search_tsv, tsq)
    like = f"%{q.strip()}%"
    exact = case((Invoice.invoice_number.ilike(like), 1.0), else_=0.0) + case(
        (Invoice.vendor_name.ilike(like), 0.5), else_=0.0
    )
    headline = func.ts_headline(
        "english", func.coalesce(Invoice.search_text, ""), tsq,
        "MaxFragments=2, MaxWords=18, MinWords=6, StartSel=<mark>, StopSel=</mark>",
    )
    stmt = (
        select(Document, Invoice, (rank + exact).label("score"), headline.label("snippet"))
        .join(Invoice, Invoice.document_id == Document.id)
        .where(or_(Invoice.search_tsv.op("@@")(tsq), Invoice.invoice_number.ilike(like), Invoice.vendor_name.ilike(like)))
        .order_by(literal_column("score").desc())
        .limit(limit)
    )
    return [_row(d, i, s, snip) for d, i, s, snip in db.execute(stmt).all()]


def semantic_search(db: Session, q: str, limit: int = 20) -> list[dict]:
    vec = embed_text(q)
    dist = Invoice.embedding.cosine_distance(bindparam("qv", vec, type_=Invoice.embedding.type))
    stmt = (
        select(Document, Invoice, (1 - dist).label("score"))
        .join(Invoice, Invoice.document_id == Document.id)
        .where(Invoice.embedding.is_not(None))
        .order_by(dist)
        .limit(limit)
    )
    return [_row(d, i, s) for d, i, s in db.execute(stmt).all()]


def hybrid_search(db: Session, q: str, limit: int = 20) -> list[dict]:
    """Reciprocal-rank fusion of keyword and semantic results."""
    kw, sem = keyword_search(db, q, limit * 2), semantic_search(db, q, limit * 2)
    fused: dict[str, dict] = {}
    for results in (kw, sem):
        for rank, r in enumerate(results):
            entry = fused.setdefault(r["document_id"], {**r, "score": 0.0})
            entry["score"] += 1.0 / (RRF_K + rank + 1)
            if r.get("snippet") and not entry.get("snippet"):
                entry["snippet"] = r["snippet"]
    out = sorted(fused.values(), key=lambda r: r["score"], reverse=True)[:limit]
    for r in out:
        r["score"] = round(r["score"], 5)
    return out
