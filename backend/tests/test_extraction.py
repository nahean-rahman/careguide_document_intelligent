from datetime import date
from decimal import Decimal

import pytest

from app.extraction.extractor import extract_invoice
from app.extraction.heuristics import extract_from_text
from app.ingestion.parsers import detect_file_type, parse_file
from eval.generate_samples import PDF_TEMPLATES, csv_export, csv_form, scan, xlsx_form

TEXT = """ACME Home Care Ltd                                   INVOICE
12 River Street, Dhaka
                                       Invoice No:    AC-7781
                                       Invoice Date:  March 15, 2024
                                       Due Date:      April 14, 2024
Bill To:
Mrs. Ayesha Rahman
Description                          Qty      Unit Price      Amount
Night shift care                     2        150.00          300.00
Glucose test strips (50)             3        20.00           60.00
                                     Subtotal                 $360.00
                                     Tax (5%)                 $18.00
                                     Total                    $378.00
"""


def test_extract_from_text_fields():
    inv = extract_from_text(TEXT)
    assert inv.vendor_name == "ACME Home Care Ltd"
    assert inv.invoice_number == "AC-7781"
    assert inv.invoice_date == date(2024, 3, 15) and inv.due_date == date(2024, 4, 14)
    assert inv.bill_to == "Mrs. Ayesha Rahman"
    assert (inv.subtotal, inv.tax, inv.total) == (Decimal("360.00"), Decimal("18.00"), Decimal("378.00"))
    assert inv.currency == "USD"
    assert [li.description for li in inv.line_items] == ["Night shift care", "Glucose test strips (50)"]
    assert inv.line_items[0].quantity == 2 and inv.line_items[0].unit_price == Decimal("150.00")
    assert inv.confidence["total"] > 0.9  # totals are internally consistent


def test_tax_invoice_title_is_not_tax_amount():
    inv = extract_from_text("TAX INVOICE      Some Vendor Ltd\n77 Market Ave, Austin\nInvoice # 1234\nTotal  10.00")
    assert inv.tax is None and inv.total == Decimal("10.00")


def _check(inv, truth):
    assert inv.vendor_name.lower() == truth.vendor.lower()
    assert inv.invoice_number == truth.number
    assert inv.invoice_date == truth.issued and inv.due_date == truth.due
    assert inv.total == truth.total and inv.subtotal == truth.subtotal and inv.tax == truth.tax
    assert len(inv.line_items) == len(truth.items)
    assert [li.amount for li in inv.line_items] == [i.amount for i in truth.items]


@pytest.mark.parametrize("template", [t for t in PDF_TEMPLATES if t != "stacked"])
def test_text_pdf_templates(template, sample_invoice, tmp_dir):
    if template == "european":
        sample_invoice.currency = "EUR"
    path = tmp_dir / f"{template}.pdf"
    PDF_TEMPLATES[template](sample_invoice, path)
    parsed = parse_file(path, "pdf")
    assert parsed.method == "pdf-text"
    inv = extract_invoice(parsed)
    _check(inv, sample_invoice)
    assert inv.currency == sample_invoice.currency


def test_scanned_pdf_uses_ocr(sample_invoice, tmp_dir):
    import random

    src = tmp_dir / "src.pdf"
    PDF_TEMPLATES["classic"](sample_invoice, src)
    out = tmp_dir / "scan.pdf"
    scan(src, out, random.Random(1), as_pdf=True)
    parsed = parse_file(out, "pdf")
    assert parsed.method == "ocr"
    inv = extract_invoice(parsed)
    assert inv.invoice_number == sample_invoice.number
    assert inv.total == sample_invoice.total
    assert inv.method == "heuristic-ocr"


def test_image_ocr(sample_invoice, tmp_dir):
    import random

    src = tmp_dir / "src.pdf"
    PDF_TEMPLATES["minimal"](sample_invoice, src)
    out = tmp_dir / "photo.png"
    scan(src, out, random.Random(2), as_pdf=False)
    assert detect_file_type("photo.png") == "image"
    inv = extract_invoice(parse_file(out, "image"))
    assert inv.invoice_number == sample_invoice.number
    assert inv.total == sample_invoice.total


@pytest.mark.parametrize("writer,ext,ftype", [(xlsx_form, ".xlsx", "xlsx"), (csv_export, ".csv", "csv"),
                                              (csv_form, ".csv", "csv")])
def test_spreadsheets(writer, ext, ftype, sample_invoice, tmp_dir):
    path = tmp_dir / f"inv{ext}"
    writer(sample_invoice, path)
    assert detect_file_type(path.name, None, path.read_bytes()[:8]) == ftype
    inv = extract_invoice(parse_file(path, ftype))
    _check(inv, sample_invoice)
    assert inv.bill_to == sample_invoice.customer


def test_unsupported_type():
    from app.ingestion.parsers import UnsupportedFileType

    with pytest.raises(UnsupportedFileType):
        detect_file_type("notes.docx")


def test_parallel_ocr_keeps_page_order_and_text(tmp_dir, monkeypatch):
    """Scanned pages are OCR'd several at a time; the result must equal one-at-a-time OCR."""
    import random

    from pdf2image import convert_from_path

    from app.config import get_settings
    from app.ingestion.parsers import parse_pdf
    from eval import generate_samples as gs

    rng = random.Random(5)
    pages = []
    for i, t in enumerate(["classic", "modern", "minimal"]):
        gs.PDF_TEMPLATES[t](gs.random_invoice(rng), tmp_dir / f"p{i}.pdf")
        pages.append(convert_from_path(str(tmp_dir / f"p{i}.pdf"), dpi=150)[0].convert("L"))
    scanned = tmp_dir / "scanned3.pdf"
    pages[0].save(scanned, "PDF", resolution=150, save_all=True, append_images=pages[1:])

    seen = []
    monkeypatch.setattr(get_settings(), "ocr_workers", 1)
    one = parse_pdf(scanned)
    monkeypatch.setattr(get_settings(), "ocr_workers", 3)
    many = parse_pdf(scanned, progress=lambda d, n: seen.append((d, n)))
    assert one.method == many.method == "ocr" and many.ocr_pages == [0, 1, 2]
    assert many.page_texts == one.page_texts and all(t.strip() for t in many.page_texts)
    assert seen[-1] == (3, 3)
