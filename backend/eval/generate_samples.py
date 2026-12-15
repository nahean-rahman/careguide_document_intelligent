"""Generate the synthetic evaluation set: invoices in several layouts and formats
with ground-truth JSON.

    python -m eval.generate_samples --out ../samples [--seed 7] [--templates ...]

Formats: text PDFs (reportlab), scanned PDFs and images (the PDF rasterised,
rotated, blurred, noised and JPEG-compressed), Excel (form layout) and CSV
(export and form layouts). Some invoices have deliberate arithmetic errors and
some are duplicates of others, so validation and duplicate detection can be
scored too. All vendor and customer names are fictional.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import shutil
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

VENDORS = [
    ("Brightpath Medical Supplies Ltd", "14 Harbour Road, Chattogram"),
    ("Northwind Care Services LLC", "220 Elm Street, Springfield, IL"),
    ("Lotus Pharma Distributors", "House 9, Road 4, Dhanmondi, Dhaka"),
    ("Greenleaf Home Nursing GmbH", "Lindenstrasse 12, 10969 Berlin"),
    ("Apex Diagnostics Inc", "77 Market Ave, Austin, TX"),
    ("Sunrise Physio Clinic", "3 Kings Parade, Cambridge CB2 1SJ"),
    ("BlueRiver Laboratory Services", "5 Lake View, Pune 411001"),
    ("Evergreen Mobility Aids Co.", "18 Station Rd, Leeds LS1 4DY"),
    ("Medisure Billing Partners", "41 Gulshan Avenue, Dhaka 1212"),
    ("Silverline Elder Care Pvt Ltd", "12 MG Road, Bengaluru 560001"),
]
CUSTOMERS = ["CareGuide Health Ltd", "Riverside Family Clinic", "Mrs. Ayesha Rahman", "St. Anne Care Home",
             "Harborview Rehab Center", "Mr. Daniel Okafor", "Green Valley Hospice"]
ITEMS = [
    ("Home nursing visit", 35, 90), ("Physiotherapy session", 40, 120), ("Wound dressing kit", 8, 25),
    ("Blood test panel", 20, 80), ("Wheelchair rental (monthly)", 45, 150), ("Caregiver hours", 12, 30),
    ("Medication management review", 50, 140), ("Disposable gloves (box of 100)", 6, 15),
    ("Mobility assessment", 60, 180), ("Oxygen concentrator rental", 70, 200), ("Telehealth consultation", 25, 75),
    ("Incontinence supplies pack", 15, 40), ("Glucose test strips (50)", 18, 35), ("Night shift care", 90, 220),
]
CURRENCIES = {"USD": "$", "EUR": "€", "GBP": "£", "BDT": "Tk ", "INR": "Rs. "}
TAX_RATES = [Decimal("0"), Decimal("5"), Decimal("7.5"), Decimal("10"), Decimal("15"), Decimal("20")]
CENT = Decimal("0.01")


@dataclass
class Item:
    description: str
    quantity: Decimal
    unit_price: Decimal

    @property
    def amount(self) -> Decimal:
        return (self.quantity * self.unit_price).quantize(CENT, ROUND_HALF_UP)


@dataclass
class Inv:
    vendor: str
    vendor_addr: str
    number: str
    issued: date
    due: date
    customer: str
    currency: str
    items: list[Item]
    tax_rate: Decimal
    total_override: Decimal | None = None  # deliberate error
    notes: list[str] = field(default_factory=list)

    @property
    def subtotal(self) -> Decimal:
        return sum((i.amount for i in self.items), Decimal("0"))

    @property
    def tax(self) -> Decimal:
        return (self.subtotal * self.tax_rate / 100).quantize(CENT, ROUND_HALF_UP)

    @property
    def total(self) -> Decimal:
        return self.total_override if self.total_override is not None else self.subtotal + self.tax

    def truth(self) -> dict:
        return {
            "vendor_name": self.vendor, "invoice_number": self.number,
            "invoice_date": self.issued.isoformat(), "due_date": self.due.isoformat(),
            "currency": self.currency, "subtotal": str(self.subtotal), "tax": str(self.tax),
            "total": str(self.total), "bill_to": self.customer,
            "line_items": [{"description": i.description, "quantity": str(i.quantity),
                            "unit_price": str(i.unit_price), "amount": str(i.amount)} for i in self.items],
        }


def random_invoice(rng: random.Random, currency: str | None = None) -> Inv:
    vendor, addr = rng.choice(VENDORS)
    issued = date(2024, 1, 1) + timedelta(days=rng.randint(0, 600))
    items = []
    for desc, lo, hi in rng.sample(ITEMS, rng.randint(2, 6)):
        qty = Decimal(rng.choice([1, 1, 2, 3, 4, 5, 8, 10, 12]))
        price = Decimal(rng.randint(lo * 100, hi * 100)) / 100
        if currency in ("BDT", "INR") or (currency is None and rng.random() < 0.1):
            price = (price * 100).quantize(Decimal("1"))
        items.append(Item(desc, qty, price.quantize(CENT)))
    prefix = rng.choice(["INV-", "INV", "", "CG-", "BL/"])
    number = f"{prefix}{issued.year}-{rng.randint(100, 9999):04d}" if prefix else str(rng.randint(10000, 99999))
    return Inv(vendor, addr, number, issued, issued + timedelta(days=rng.choice([7, 14, 15, 30, 45])),
               rng.choice(CUSTOMERS), currency or rng.choice(list(CURRENCIES)), items, rng.choice(TAX_RATES))


# -------------------------------------------------------------- formatting
def money(v: Decimal, cur: str, style: str = "us", symbol: bool = True) -> str:
    s = f"{v:,.2f}"
    if style == "eu":
        s = s.replace(",", "X").replace(".", ",").replace("X", ".")
        return f"{s} {CURRENCIES[cur].strip()}" if symbol and cur == "EUR" else s
    return f"{CURRENCIES[cur]}{s}" if symbol else s


def fmt_date(d: date, style: str) -> str:
    return {
        "long": d.strftime("%B %d, %Y").replace(" 0", " "),
        "iso": d.isoformat(),
        "dmy": d.strftime("%d/%m/%Y"),
        "dot": d.strftime("%d.%m.%Y"),
        "short": d.strftime("%d %b %Y"),
        "mdy": d.strftime("%m/%d/%Y"),
    }[style]


def qty_str(q: Decimal) -> str:
    return str(int(q)) if q == q.to_integral_value() else str(q)


# ------------------------------------------------------------ PDF layouts
def _canvas(path: Path):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(str(path), pagesize=A4)
    return c, A4


def _font(c, bold=False, size=10):
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    # DejaVu has €, £ glyphs; fall back to Helvetica if missing.
    try:
        name = "DejaVuSans-Bold" if bold else "DejaVuSans"
        if name not in pdfmetrics.getRegisteredFontNames():
            path = f"/usr/share/fonts/truetype/dejavu/{name}.ttf"
            pdfmetrics.registerFont(TTFont(name, path))
        c.setFont(name, size)
    except Exception:
        c.setFont("Helvetica-Bold" if bold else "Helvetica", size)


def pdf_classic(inv: Inv, path: Path):
    """Vendor top-left, meta block top-right, bordered table, totals bottom-right."""
    c, (w, h) = _canvas(path)
    _font(c, True, 18); c.drawString(50, h - 60, inv.vendor)
    _font(c, False, 9); c.drawString(50, h - 76, inv.vendor_addr); c.drawString(50, h - 88, "Tel: +1 555 0100")
    _font(c, True, 22); c.drawRightString(w - 50, h - 60, "INVOICE")
    _font(c, False, 10)
    meta = [("Invoice No:", inv.number), ("Invoice Date:", fmt_date(inv.issued, "long")),
            ("Due Date:", fmt_date(inv.due, "long"))]
    for k, (a, b) in enumerate(meta):
        c.drawString(w - 230, h - 90 - k * 14, a); c.drawRightString(w - 50, h - 90 - k * 14, b)
    _font(c, True, 10); c.drawString(50, h - 150, "Bill To:")
    _font(c, False, 10); c.drawString(50, h - 164, inv.customer)
    y = h - 210
    cols = [50, 330, 400, 480]
    _font(c, True, 10)
    for x, t in zip(cols, ["Description", "Qty", "Unit Price", "Amount"]):
        c.drawString(x, y, t)
    c.line(50, y - 4, w - 50, y - 4)
    _font(c, False, 10)
    for it in inv.items:
        y -= 18
        c.drawString(cols[0], y, it.description); c.drawString(cols[1], y, qty_str(it.quantity))
        c.drawString(cols[2], y, money(it.unit_price, inv.currency, symbol=False))
        c.drawString(cols[3], y, money(it.amount, inv.currency, symbol=False))
    c.line(50, y - 8, w - 50, y - 8)
    y -= 30
    rows = [("Subtotal", inv.subtotal), (f"Tax ({inv.tax_rate.normalize()}%)", inv.tax), ("Total", inv.total)]
    for label, v in rows:
        _font(c, label == "Total", 10)
        c.drawString(380, y, label); c.drawRightString(w - 50, y, money(v, inv.currency))
        y -= 16
    _font(c, False, 8); c.drawString(50, 60, "Thank you for your business. Payment terms: net 30.")
    c.save()


def pdf_modern(inv: Inv, path: Path):
    """'TAX INVOICE' banner, numbered rows, Net/VAT/Amount Due, dd/mm/yyyy dates."""
    c, (w, h) = _canvas(path)
    c.setFillColorRGB(0.12, 0.3, 0.45); c.rect(0, h - 90, w, 90, fill=1, stroke=0)
    c.setFillColorRGB(1, 1, 1); _font(c, True, 20); c.drawString(40, h - 55, "TAX INVOICE")
    _font(c, False, 11); c.drawRightString(w - 40, h - 45, inv.vendor)
    _font(c, False, 8); c.drawRightString(w - 40, h - 60, inv.vendor_addr)
    c.setFillColorRGB(0, 0, 0); _font(c, False, 10)
    c.drawString(40, h - 120, f"Invoice # {inv.number}")
    c.drawString(40, h - 135, f"Issue Date: {fmt_date(inv.issued, 'dmy')}")
    c.drawString(40, h - 150, f"Payment Due: {fmt_date(inv.due, 'dmy')}")
    c.drawString(330, h - 120, "Billed To:"); c.drawString(330, h - 135, inv.customer)
    y = h - 200
    _font(c, True, 10)
    for x, t in zip([40, 65, 340, 400, 480], ["#", "Item", "Qty", "Rate", "Amount"]):
        c.drawString(x, y, t)
    _font(c, False, 10)
    for n, it in enumerate(inv.items, 1):
        y -= 18
        c.drawString(40, y, str(n)); c.drawString(65, y, it.description); c.drawString(340, y, qty_str(it.quantity))
        c.drawString(400, y, money(it.unit_price, inv.currency, symbol=False))
        c.drawString(480, y, money(it.amount, inv.currency, symbol=False))
    y -= 36
    for label, v in [("Net Amount", inv.subtotal), (f"VAT {inv.tax_rate.normalize()}%", inv.tax), ("Amount Due", inv.total)]:
        _font(c, label == "Amount Due", 10)
        c.drawString(360, y, label); c.drawRightString(w - 40, y, money(v, inv.currency))
        y -= 16
    _font(c, False, 8); c.drawString(40, 50, f"All amounts in {inv.currency}.")
    c.save()


def pdf_minimal(inv: Inv, path: Path):
    """Plain labelled lines ('From:', 'Invoice Number:'), Service/Hours/Rate/Total, GST, Grand Total."""
    c, (w, h) = _canvas(path)
    _font(c, False, 10)
    y = h - 60
    for line in [f"From: {inv.vendor}", inv.vendor_addr, "", f"To: {inv.customer}", "",
                 f"Invoice Number: {inv.number}", f"Date of Issue: {fmt_date(inv.issued, 'short')}",
                 f"Due Date: {fmt_date(inv.due, 'short')}", f"Currency: {inv.currency}"]:
        c.drawString(60, y, line); y -= 15
    y -= 15
    _font(c, True, 10)
    for x, t in zip([60, 330, 400, 480], ["Service", "Hours", "Rate", "Total"]):
        c.drawString(x, y, t)
    _font(c, False, 10)
    for it in inv.items:
        y -= 16
        c.drawString(60, y, it.description); c.drawString(330, y, qty_str(it.quantity))
        c.drawString(400, y, money(it.unit_price, inv.currency, symbol=False))
        c.drawString(480, y, money(it.amount, inv.currency, symbol=False))
    y -= 30
    for label, v in [("Sub-total:", inv.subtotal), ("GST:", inv.tax), ("Grand Total:", inv.total)]:
        c.drawString(330, y, label); c.drawString(480, y, money(v, inv.currency, symbol=False)); y -= 15
    c.save()


def pdf_european(inv: Inv, path: Path):
    """Meta on the right of the address block, dd.mm.yyyy dates, 1.234,56 amounts, wrapped descriptions."""
    c, (w, h) = _canvas(path)
    _font(c, True, 14); c.drawString(50, h - 50, inv.vendor)
    _font(c, False, 9); c.drawString(50, h - 64, inv.vendor_addr)
    _font(c, False, 10)
    c.drawString(50, h - 110, "Invoice to:"); c.drawString(50, h - 124, inv.customer)
    c.drawString(330, h - 110, "Invoice no."); c.drawString(440, h - 110, inv.number)
    c.drawString(330, h - 124, "Date"); c.drawString(440, h - 124, fmt_date(inv.issued, "dot"))
    c.drawString(330, h - 138, "Due date"); c.drawString(440, h - 138, fmt_date(inv.due, "dot"))
    y = h - 190
    _font(c, True, 10)
    for x, t in zip([50, 300, 370, 470], ["Description", "Quantity", "Unit price", "Amount"]):
        c.drawString(x, y, t)
    _font(c, False, 10)
    for it in inv.items:
        y -= 18
        desc = it.description
        first, rest = (desc, "") if len(desc) < 26 else (desc[: desc.rfind(" ", 0, 26)], desc[desc.rfind(" ", 0, 26) + 1:])
        c.drawString(50, y, first); c.drawString(300, y, qty_str(it.quantity))
        c.drawString(370, y, money(it.unit_price, inv.currency, "eu", symbol=False))
        c.drawString(470, y, money(it.amount, inv.currency, "eu", symbol=False))
        if rest:
            y -= 13; c.drawString(50, y, rest)
    y -= 32
    for label, v in [("Total excl. VAT", inv.subtotal), (f"VAT {inv.tax_rate.normalize()} %", inv.tax),
                     ("Total incl. VAT", inv.total)]:
        c.drawString(330, y, label); c.drawRightString(w - 50, y, f"{money(v, inv.currency, 'eu', symbol=False)} {inv.currency}")
        y -= 15
    c.save()


def pdf_receipt(inv: Inv, path: Path):
    """Narrow statement-style layout: 'Bill No', 'Dated', 'Pay by', Particulars/Price, 'Balance Due'."""
    c, (w, h) = _canvas(path)
    _font(c, True, 13); c.drawCentredString(w / 2, h - 50, inv.vendor.upper())
    _font(c, False, 9); c.drawCentredString(w / 2, h - 64, inv.vendor_addr)
    _font(c, True, 11); c.drawCentredString(w / 2, h - 90, "INVOICE")
    _font(c, False, 10)
    c.drawString(120, h - 120, f"Bill No: {inv.number}"); c.drawString(330, h - 120, f"Dated: {fmt_date(inv.issued, 'mdy')}")
    c.drawString(120, h - 135, f"Customer: {inv.customer}"); c.drawString(330, h - 135, f"Pay by: {fmt_date(inv.due, 'mdy')}")
    y = h - 175
    _font(c, True, 10)
    for x, t in zip([120, 330, 380, 450], ["Particulars", "Units", "Price", "Amount"]):
        c.drawString(x, y, t)
    _font(c, False, 10)
    for it in inv.items:
        y -= 16
        c.drawString(120, y, it.description[:34]); c.drawString(330, y, qty_str(it.quantity))
        c.drawRightString(430, y, money(it.unit_price, inv.currency, symbol=False))
        c.drawRightString(500, y, money(it.amount, inv.currency, symbol=False))
    y -= 28
    for label, v in [("Subtotal", inv.subtotal), ("Sales Tax", inv.tax), ("Balance Due", inv.total)]:
        c.drawString(330, y, label); c.drawRightString(500, y, money(v, inv.currency)); y -= 15
    c.save()


def pdf_stacked(inv: Inv, path: Path):
    """HELD-OUT template (not used while writing the extraction rules): labels stacked
    above their values, dd-Mon-yyyy dates, amounts suffixed with the currency code."""
    c, (w, h) = _canvas(path)
    _font(c, True, 16); c.drawCentredString(w / 2, h - 50, inv.vendor)
    _font(c, False, 9); c.drawCentredString(w / 2, h - 64, inv.vendor_addr)
    _font(c, False, 12); c.drawCentredString(w / 2, h - 86, "Invoice")
    _font(c, True, 9)
    for x, t in zip([50, 200, 350], ["Invoice Number", "Invoice Date", "Due Date"]):
        c.drawString(x, h - 120, t)
    _font(c, False, 10)
    for x, t in zip([50, 200, 350], [inv.number, inv.issued.strftime("%d-%b-%Y"), inv.due.strftime("%d-%b-%Y")]):
        c.drawString(x, h - 134, t)
    _font(c, True, 9); c.drawString(50, h - 165, "Customer")
    _font(c, False, 10); c.drawString(50, h - 179, inv.customer)
    y = h - 220
    _font(c, True, 9)
    for x, t in zip([50, 300, 370, 460], ["Item Description", "Units", "Unit Cost", "Line Total"]):
        c.drawString(x, y, t)
    _font(c, False, 10)
    for it in inv.items:
        y -= 17
        c.drawString(50, y, it.description); c.drawString(300, y, qty_str(it.quantity))
        c.drawString(370, y, f"{it.unit_price:,.2f}"); c.drawString(460, y, f"{it.amount:,.2f}")
    y -= 30
    for label, v in [("Subtotal", inv.subtotal), ("Tax Amount", inv.tax), ("Total Due", inv.total)]:
        c.drawString(340, y, label); c.drawRightString(w - 50, y, f"{v:,.2f} {inv.currency}"); y -= 15
    c.save()


PDF_TEMPLATES = {"stacked": pdf_stacked, "classic": pdf_classic, "modern": pdf_modern, "minimal": pdf_minimal,
                 "european": pdf_european, "receipt": pdf_receipt}


# ---------------------------------------------------------- scans / images
def scan(pdf_path: Path, out_path: Path, rng: random.Random, as_pdf: bool):
    from pdf2image import convert_from_path
    from PIL import Image, ImageFilter
    import numpy as np

    img = convert_from_path(str(pdf_path), dpi=150)[0].convert("L")
    img = img.rotate(rng.uniform(-1.2, 1.2), expand=True, fillcolor=255, resample=Image.BICUBIC)
    img = img.filter(ImageFilter.GaussianBlur(rng.uniform(0.3, 0.8)))
    arr = np.asarray(img).astype("float32")
    arr = arr * rng.uniform(0.85, 0.95) + rng.uniform(10, 25)  # greyish paper
    arr += np.random.default_rng(rng.randint(0, 10**6)).normal(0, rng.uniform(4, 10), arr.shape)
    img = Image.fromarray(arr.clip(0, 255).astype("uint8"))
    if as_pdf:
        img.save(out_path, "PDF", resolution=150)
    elif out_path.suffix.lower() in (".jpg", ".jpeg"):
        img.save(out_path, quality=rng.randint(55, 80))
    else:
        img.save(out_path)


# ------------------------------------------------------------ spreadsheets
def xlsx_form(inv: Inv, path: Path):
    from openpyxl import Workbook

    wb = Workbook(); ws = wb.active; ws.title = "Invoice"
    ws["A1"] = inv.vendor; ws["A2"] = inv.vendor_addr; ws["E1"] = "INVOICE"
    ws["D3"] = "Invoice Number"; ws["E3"] = inv.number
    ws["D4"] = "Invoice Date"; ws["E4"] = inv.issued
    ws["D5"] = "Due Date"; ws["E5"] = inv.due
    ws["D6"] = "Currency"; ws["E6"] = inv.currency
    ws["A4"] = "Bill To"; ws["A5"] = inv.customer
    r = 9
    for col, t in zip("ABCD", ["Description", "Quantity", "Unit Price", "Amount"]):
        ws[f"{col}{r}"] = t
    for it in inv.items:
        r += 1
        ws[f"A{r}"] = it.description; ws[f"B{r}"] = float(it.quantity)
        ws[f"C{r}"] = float(it.unit_price); ws[f"D{r}"] = float(it.amount)
    r += 2
    for label, v in [("Subtotal", inv.subtotal), ("Tax", inv.tax), ("Total", inv.total)]:
        ws[f"C{r}"] = label; ws[f"D{r}"] = float(v); r += 1
    wb.save(path)


def csv_export(inv: Inv, path: Path):
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["invoice_number", "vendor", "invoice_date", "due_date", "customer", "currency",
                    "description", "qty", "unit_price", "line_total", "subtotal", "tax", "invoice_total"])
        for it in inv.items:
            w.writerow([inv.number, inv.vendor, inv.issued.isoformat(), inv.due.isoformat(), inv.customer,
                        inv.currency, it.description, qty_str(it.quantity), f"{it.unit_price:.2f}",
                        f"{it.amount:.2f}", f"{inv.subtotal:.2f}", f"{inv.tax:.2f}", f"{inv.total:.2f}"])


def csv_form(inv: Inv, path: Path):
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow([inv.vendor]); w.writerow([inv.vendor_addr]); w.writerow([])
        w.writerow(["Invoice No", inv.number]); w.writerow(["Date", fmt_date(inv.issued, "dmy")])
        w.writerow(["Due Date", fmt_date(inv.due, "dmy")]); w.writerow(["Bill To", inv.customer]); w.writerow([])
        w.writerow(["Item", "Qty", "Rate", "Amount"])
        for it in inv.items:
            w.writerow([it.description, qty_str(it.quantity), f"{it.unit_price:.2f}", f"{it.amount:.2f}"])
        w.writerow([])
        w.writerow(["", "", "Subtotal", f"{inv.subtotal:.2f}"]); w.writerow(["", "", "Tax", f"{inv.tax:.2f}"])
        w.writerow(["", "", "Total", f"{inv.total:.2f} {inv.currency}"])


# ------------------------------------------------------------------- plan
def build(out: Path, seed: int, templates: list[str], prefix: str = "") -> list[dict]:
    rng = random.Random(seed)
    if out.exists():
        shutil.rmtree(out)
    (out / "files").mkdir(parents=True)
    (out / "ground_truth").mkdir()
    manifest: list[dict] = []

    def add(name: str, inv: Inv, fmt: str, layout: str, expect_valid=True, duplicate_of=None):
        gt = inv.truth()
        # spreadsheets carry no address lines; the scorer accepts either form of bill_to
        manifest.append({"file": name, "format": fmt, "layout": layout, "expected_valid": expect_valid,
                         "expected_duplicate_of": duplicate_of})
        (out / "ground_truth" / f"{name}.json").write_text(json.dumps(
            {**gt, "expected_valid": expect_valid, "expected_duplicate_of": duplicate_of, "format": fmt,
             "layout": layout}, indent=2))

    tmp = out / "_tmp"; tmp.mkdir()
    n = 0
    pdfs: list[tuple[str, Inv]] = []
    # text PDFs: 2 per template
    for t in templates:
        for _ in range(2):
            n += 1
            cur = "EUR" if t == "european" else None
            inv = random_invoice(rng, cur)
            name = f"{prefix}{n:02d}_{t}.pdf"
            PDF_TEMPLATES[t](inv, out / "files" / name)
            add(name, inv, "pdf-text", t)
            pdfs.append((name, inv))
    # scanned PDFs and images: one per template each
    for kind in ("scan-pdf", "image"):
        for t in templates:
            n += 1
            inv = random_invoice(rng, "EUR" if t == "european" else None)
            src = tmp / f"{n}.pdf"
            PDF_TEMPLATES[t](inv, src)
            ext = ".pdf" if kind == "scan-pdf" else rng.choice([".png", ".jpg"])
            name = f"{prefix}{n:02d}_{t}_{'scanned' if kind == 'scan-pdf' else 'photo'}{ext}"
            scan(src, out / "files" / name, rng, as_pdf=kind == "scan-pdf")
            add(name, inv, kind, t)
    # spreadsheets
    for fn, fmt, ext in [(xlsx_form, "xlsx", ".xlsx"), (xlsx_form, "xlsx", ".xlsx"), (csv_export, "csv-export", ".csv"),
                         (csv_export, "csv-export", ".csv"), (csv_form, "csv-form", ".csv"), (csv_form, "csv-form", ".csv")]:
        n += 1
        inv = random_invoice(rng)
        name = f"{prefix}{n:02d}_{fmt}{ext}"
        fn(inv, out / "files" / name)
        add(name, inv, fmt, fmt)
    # invoices with deliberate arithmetic errors (validation must flag them)
    for t in templates[:3]:
        n += 1
        inv = random_invoice(rng)
        inv.total_override = inv.subtotal + inv.tax + Decimal(rng.choice([10, 25, 100]))
        name = f"{prefix}{n:02d}_{t}_badtotal.pdf"
        PDF_TEMPLATES[t](inv, out / "files" / name)
        add(name, inv, "pdf-text", t, expect_valid=False)
    # duplicates: exact re-send, re-scan of a PDF, and the same invoice exported as CSV
    src_name, src_inv = pdfs[0]
    n += 1; name = f"{prefix}{n:02d}_dup_exact_copy.pdf"
    shutil.copy(out / "files" / src_name, out / "files" / name)
    add(name, src_inv, "pdf-text", "duplicate", expect_valid=False, duplicate_of=src_name)
    src_name, src_inv = pdfs[2]
    n += 1; name = f"{prefix}{n:02d}_dup_rescan.png"
    scan(out / "files" / src_name, out / "files" / name, rng, as_pdf=False)
    add(name, src_inv, "image", "duplicate", expect_valid=False, duplicate_of=src_name)
    src_name, src_inv = pdfs[4]
    n += 1; name = f"{prefix}{n:02d}_dup_export.csv"
    csv_export(src_inv, out / "files" / name)
    add(name, src_inv, "csv-export", "duplicate", expect_valid=False, duplicate_of=src_name)

    shutil.rmtree(tmp)
    (out / "manifest.json").write_text(json.dumps({"seed": seed, "templates": templates, "files": manifest}, indent=2))
    return manifest


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(__file__).resolve().parents[2] / "samples"))
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--templates", nargs="*", default=[t for t in PDF_TEMPLATES if t != "stacked"])
    ap.add_argument("--prefix", default="")
    a = ap.parse_args()
    m = build(Path(a.out), a.seed, a.templates, a.prefix)
    print(f"wrote {len(m)} invoices to {a.out}")


if __name__ == "__main__":
    main()
