from datetime import date
from decimal import Decimal as D

from app.duplicates import Candidate, find_duplicate, similarity


def c(id_, sha="x", vendor="Brightpath Medical Supplies Ltd", number="INV-2024-0042", total=D("100.00"),
      d=date(2024, 3, 1)):
    return Candidate(id_, sha, vendor, number, total, d)


def test_identical_hash():
    m = find_duplicate(c(2, sha="abc", number="other"), [c(1, sha="abc")])
    assert m and m.document_id == 1 and m.score == 1.0 and "SHA-256" in m.reason


def test_fuzzy_match_rescan():
    # OCR'd vendor variant and punctuation differences in the number
    m = find_duplicate(c(2, sha="b", vendor="BRIGHTPATH MEDICAL SUPPLIES", number="INV 2024 0042"), [c(1, sha="a")])
    assert m and m.document_id == 1 and m.score >= 0.85


def test_same_vendor_different_invoice_is_not_duplicate():
    assert find_duplicate(c(2, sha="b", number="INV-2024-0043", total=D("250.00")), [c(1, sha="a")]) is None


def test_same_vendor_same_total_same_date_different_number():
    assert find_duplicate(c(2, sha="b", number="INV-2024-7777"), [c(1, sha="a")]) is None


def test_ocr_mangled_vendor_but_same_number_total_date():
    m = find_duplicate(c(2, sha="b", vendor="LE ee ies Supplies"), [c(1, sha="a")])
    assert m is not None


def test_sparse_records_do_not_match():
    a = Candidate(1, "a", None, None, D("100.00"), None)
    b = Candidate(2, "b", None, None, D("100.00"), None)
    assert similarity(a, b)[0] == 0.0
    assert find_duplicate(b, [a]) is None


def test_skips_self():
    assert find_duplicate(c(1), [c(1)]) is None
