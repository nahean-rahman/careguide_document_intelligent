from datetime import date
from decimal import Decimal as D

from app.extraction.schema import InvoiceData, LineItemData
from app.validation import has_errors, validate_invoice


def make(**kw):
    base = dict(vendor_name="V Ltd", invoice_number="1", invoice_date=date(2024, 1, 10), due_date=date(2024, 2, 9),
                currency="USD", subtotal=D("30.00"), tax=D("3.00"), total=D("33.00"),
                line_items=[LineItemData("a", D("1"), D("10.00"), D("10.00")), LineItemData("b", D("2"), D("10.00"), D("20.00"))])
    base.update(kw)
    return InvoiceData(**base)


def codes(inv, **kw):
    return {i.code for i in validate_invoice(inv, today=date(2025, 1, 1), **kw)}


def test_valid_invoice_has_no_errors():
    issues = validate_invoice(make(), today=date(2025, 1, 1))
    assert not has_errors(issues) and issues == []


def test_total_mismatch():
    assert "total_mismatch" in codes(make(total=D("40.00")))


def test_line_sum_mismatch():
    assert "line_items_sum_mismatch" in codes(make(subtotal=D("31.00"), total=D("34.00")))


def test_line_amount_mismatch_is_warning():
    inv = make(line_items=[LineItemData("a", D("2"), D("10.00"), D("25.00")), LineItemData("b", D("1"), D("5.00"), D("5.00"))])
    issues = validate_invoice(inv, today=date(2025, 1, 1))
    assert any(i.code == "line_amount_mismatch" and i.severity == "warning" for i in issues)


def test_missing_required_fields():
    c = codes(make(vendor_name=None, invoice_number=None, total=None))
    assert c >= {"missing_field"}
    issues = validate_invoice(make(vendor_name=None), today=date(2025, 1, 1))
    assert [i.field for i in issues if i.code == "missing_field"] == ["vendor_name"]


def test_total_without_subtotal_uses_line_sum():
    assert "total_mismatch" not in codes(make(subtotal=None))
    assert "total_mismatch" in codes(make(subtotal=None, total=D("50.00")))


def test_date_sanity():
    assert "future_date" in codes(make(invoice_date=date(2030, 1, 1), due_date=date(2030, 2, 1)))
    assert "due_before_issue" in codes(make(due_date=date(2023, 12, 1)))
    assert "date_out_of_range" in codes(make(invoice_date=date(1990, 1, 1), due_date=None))


def test_currency_checks():
    assert "missing_currency" in codes(make(currency=None))
    assert "unknown_currency" in codes(make(currency="XYZ"))
