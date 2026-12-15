"""Pluggable LLM provider interface.

The system works fully without an LLM (LLM_PROVIDER=none, the default):
extraction is layout-aware parsing + rules. Setting LLM_PROVIDER=ollama
(local model) or LLM_PROVIDER=anthropic with ANTHROPIC_API_KEY adds a
refinement pass that corrects/fills the rule-based draft. Any provider
failure falls back to the heuristic result.
"""
from __future__ import annotations

import json
import logging
import re
from abc import ABC, abstractmethod
from decimal import Decimal

import httpx

from ..config import Settings, get_settings
from .normalize import parse_amount, parse_date
from .prompts import SYSTEM_PROMPT, USER_TEMPLATE
from .schema import FIELDS, InvoiceData, LineItemData

logger = logging.getLogger(__name__)
MAX_TEXT_CHARS = 12000


class LLMProvider(ABC):
    name = "base"

    @abstractmethod
    def complete(self, system: str, user: str) -> str: ...

    def extract(self, text: str, draft: InvoiceData) -> dict | None:
        user = USER_TEMPLATE.format(draft=json.dumps(draft.to_json(), default=str), text=text[:MAX_TEXT_CHARS])
        raw = self.complete(SYSTEM_PROMPT, user)
        return parse_json_object(raw)


class NoLLM(LLMProvider):
    name = "none"

    def complete(self, system: str, user: str) -> str:  # pragma: no cover - never called
        raise RuntimeError("no LLM configured")

    def extract(self, text, draft):
        return None


class OllamaProvider(LLMProvider):
    name = "ollama"

    def __init__(self, s: Settings):
        self.url, self.model, self.timeout = s.ollama_url.rstrip("/"), s.ollama_model, s.llm_timeout_seconds

    def complete(self, system: str, user: str) -> str:
        r = httpx.post(
            f"{self.url}/api/chat",
            json={"model": self.model, "stream": False, "format": "json", "options": {"temperature": 0},
                  "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]},
            timeout=self.timeout,
        )
        r.raise_for_status()
        return r.json()["message"]["content"]


class AnthropicProvider(LLMProvider):
    name = "anthropic"

    def __init__(self, s: Settings):
        if not s.anthropic_api_key:
            raise ValueError("LLM_PROVIDER=anthropic requires ANTHROPIC_API_KEY")
        self.key, self.model, self.timeout = s.anthropic_api_key, s.anthropic_model, s.llm_timeout_seconds

    def complete(self, system: str, user: str) -> str:
        r = httpx.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": self.key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": self.model, "max_tokens": 2048, "system": system,
                  "messages": [{"role": "user", "content": user}]},
            timeout=self.timeout,
        )
        r.raise_for_status()
        return "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")


def get_provider(s: Settings | None = None) -> LLMProvider:
    s = s or get_settings()
    name = (s.llm_provider or "none").lower()
    if name == "ollama":
        return OllamaProvider(s)
    if name in {"anthropic", "claude"}:
        return AnthropicProvider(s)
    return NoLLM()


def parse_json_object(raw: str) -> dict | None:
    raw = raw.strip()
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.MULTILINE).strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(raw[start : end + 1])
    except json.JSONDecodeError:
        return None


def merge_llm_result(draft: InvoiceData, data: dict, provider: str) -> InvoiceData:
    """Overlay LLM values onto the draft, coercing types; keep draft values the LLM omitted."""
    out = InvoiceData(**{**draft.__dict__})
    out.confidence = dict(draft.confidence)
    for f in FIELDS:
        v = data.get(f)
        if v in (None, ""):
            continue
        if f in {"invoice_date", "due_date"}:
            v = parse_date(str(v))
        elif f in {"subtotal", "tax", "total"}:
            v = parse_amount(str(v))
        elif f == "currency":
            v = str(v).upper()[:3]
        else:
            v = str(v).strip()
        if v is not None:
            if getattr(out, f) != v:
                out.confidence[f] = 0.8
            setattr(out, f, v)
    items = data.get("line_items")
    if isinstance(items, list) and items:
        parsed = []
        for it in items:
            if not isinstance(it, dict) or not it.get("description"):
                continue
            parsed.append(LineItemData(
                description=str(it["description"]).strip(),
                quantity=parse_amount(str(it["quantity"])) if it.get("quantity") not in (None, "") else None,
                unit_price=parse_amount(str(it["unit_price"])) if it.get("unit_price") not in (None, "") else None,
                amount=parse_amount(str(it["amount"])) if it.get("amount") not in (None, "") else None,
            ))
        if parsed:
            out.line_items = parsed
    out.method = f"{draft.method}+{provider}"
    return out


def _quality(inv: InvoiceData) -> int:
    """Higher is better: number of internal consistency checks that pass."""
    q = sum(getattr(inv, f) not in (None, "") for f in FIELDS)
    amounts = [li.amount for li in inv.line_items if li.amount is not None]
    if inv.subtotal is not None and amounts and abs(sum(amounts, Decimal(0)) - inv.subtotal) <= Decimal("0.02"):
        q += 3
    if None not in (inv.subtotal, inv.total) and abs(inv.subtotal + (inv.tax or 0) - inv.total) <= Decimal("0.02"):
        q += 3
    return q


def refine_with_llm(text: str, draft: InvoiceData, provider: LLMProvider | None = None) -> InvoiceData:
    provider = provider or get_provider()
    if isinstance(provider, NoLLM):
        return draft
    try:
        data = provider.extract(text, draft)
    except Exception as exc:  # network errors, bad keys, timeouts
        logger.warning("LLM provider %s failed, keeping heuristic result: %s", provider.name, exc)
        return draft
    if not data:
        return draft
    merged = merge_llm_result(draft, data, provider.name)
    # Never let the LLM make an internally consistent draft worse.
    return merged if _quality(merged) >= _quality(draft) else draft
