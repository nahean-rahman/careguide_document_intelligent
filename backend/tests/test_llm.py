from decimal import Decimal

from app.extraction.heuristics import extract_from_text
from app.extraction.llm import LLMProvider, NoLLM, get_provider, parse_json_object, refine_with_llm
from app.config import Settings

TEXT = "Vendor Co Ltd\nInvoice No: 55\nDate: 2024-01-02\nItem  Amount\nThing   10.00\nSubtotal 10.00\nTotal 10.00"


class FakeProvider(LLMProvider):
    name = "fake"

    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def complete(self, system, user):
        self.calls.append((system, user))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def test_default_provider_is_none():
    assert isinstance(get_provider(Settings(llm_provider="none")), NoLLM)


def test_parse_json_object_handles_fences():
    assert parse_json_object('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_object("no json here") is None


def test_llm_fills_missing_fields_and_sends_prompt():
    draft = extract_from_text(TEXT)
    p = FakeProvider('{"bill_to": "Riverside Clinic", "currency": "usd", "due_date": "2024-02-01"}')
    out = refine_with_llm(TEXT, draft, p)
    assert out.bill_to == "Riverside Clinic" and out.currency == "USD" and str(out.due_date) == "2024-02-01"
    assert out.total == Decimal("10.00") and out.method.endswith("+fake")
    system, user = p.calls[0]
    assert "ONLY a JSON object" in system and "Invoice No: 55" in user


def test_llm_failure_falls_back_to_draft():
    draft = extract_from_text(TEXT)
    assert refine_with_llm(TEXT, draft, FakeProvider(RuntimeError("timeout"))) is draft
    assert refine_with_llm(TEXT, draft, FakeProvider("garbage")) is draft


def test_llm_cannot_make_consistent_draft_worse():
    draft = extract_from_text(TEXT)
    bad = FakeProvider('{"total": "99.00", "subtotal": "1.00"}')
    assert refine_with_llm(TEXT, draft, bad).total == Decimal("10.00")
