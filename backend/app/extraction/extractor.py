"""Single entry point: parsed document -> InvoiceData."""
from __future__ import annotations

from ..ingestion.parsers import ParsedDocument
from .heuristics import extract_from_text
from .llm import LLMProvider, refine_with_llm
from .schema import InvoiceData
from .tabular import extract_from_grids


def extract_invoice(parsed: ParsedDocument, provider: LLMProvider | None = None) -> InvoiceData:
    if parsed.grids:
        inv = extract_from_grids(parsed.grids, parsed.text)
    else:
        inv = extract_from_text(parsed.text)
        if parsed.method in {"ocr", "pdf-mixed"}:
            inv.method = "heuristic-ocr"
            # OCR text is noisier: discount confidences a little.
            inv.confidence = {k: round(v * 0.9, 3) for k, v in inv.confidence.items()}
    return refine_with_llm(parsed.text, inv, provider)
