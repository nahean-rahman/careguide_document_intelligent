from datetime import date
from decimal import Decimal

import pytest

from app.extraction.normalize import (detect_currency, find_amounts, guess_dayfirst, normalize_invoice_number,
                                      parse_amount, parse_date)


@pytest.mark.parametrize("raw,expected", [
    ("1,234.56", "1234.56"), ("1.234,56", "1234.56"), ("$ 99", "99.00"), ("(12.50)", "-12.50"),
    ("12,50", "12.50"), ("1,234", "1234.00"), ("1.234", "1234.00"), ("0.125", "0.13"), ("Tk 159,040.42", "159040.42"),
])
def test_parse_amount(raw, expected):
    assert parse_amount(raw) == Decimal(expected)


def test_parse_amount_none():
    assert parse_amount("n/a") is None and parse_amount(None) is None


def test_find_amounts_mixed_formats():
    vals = [a for a, _, _ in find_amounts("Total incl. VAT   1.391,14 EUR")]
    assert vals == [Decimal("1391.14")]
    vals = [a for a, _, _ in find_amounts("Widget   2   1,250.00   2,500.00")]
    assert vals == [Decimal("2"), Decimal("1250.00"), Decimal("2500.00")]


@pytest.mark.parametrize("raw,dayfirst,expected", [
    ("2024-03-15", None, date(2024, 3, 15)), ("March 5, 2024", None, date(2024, 3, 5)),
    ("15/03/2024", None, date(2024, 3, 15)), ("03/15/2024", None, date(2024, 3, 15)),
    ("04/05/2024", True, date(2024, 5, 4)), ("04/05/2024", False, date(2024, 4, 5)),
    ("07.01.2025", None, date(2025, 1, 7)), ("03-May-2024", None, date(2024, 5, 3)), ("5 Mar 2024", None, date(2024, 3, 5)),
    ("September 10, 2025", None, date(2025, 9, 10)), ("Sept 3, 2025", None, date(2025, 9, 3)),
])
def test_parse_date(raw, dayfirst, expected):
    assert parse_date(raw, dayfirst) == expected


def test_guess_dayfirst_from_unambiguous_date():
    assert guess_dayfirst("Issued 24/03/2024 due 08/04/2024") is True
    assert guess_dayfirst("Issued 03/24/2024 due 04/08/2024") is False
    assert guess_dayfirst("01/02/2024", "USD") is False


@pytest.mark.parametrize("text,code", [
    ("Total $1,200.00", "USD"), ("Summe 12,00 €", "EUR"), ("Total £5", "GBP"), ("Amount Tk 5,000", "BDT"),
    ("Currency: INR", "INR"), ("All amounts in GBP. Total 10.00", "GBP"),
])
def test_detect_currency(text, code):
    assert detect_currency(text) == code


def test_normalize_invoice_number():
    assert normalize_invoice_number("inv-2024/001") == "INV2024001"
