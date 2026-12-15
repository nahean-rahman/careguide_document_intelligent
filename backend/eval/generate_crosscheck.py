"""Samples for cross verification and for long multi-invoice PDFs.

    python -m eval.generate_crosscheck --out ../samples/crosscheck

Cross verification set (manifest.json lists what each check should find):
  invoices/   6 invoices (PDF)
  references/ records to check them against:
    statement_<n>.pdf  a supplier's copy of invoice 1 (identical) and invoice 2 (one line
                       priced differently, so line item, subtotal, tax and total differ)
    export_<n>.csv     an accounting export of invoice 4 (PDF vs CSV, identical)
    ledger.xlsx        the payables ledger: invoices 1-4, invoice 3 with a wrong total, plus a
                       row for an invoice that was never received; invoices 5 and 6 are missing
Bundle: bundle_8_invoices.pdf, 8 invoices (10 pages) in one PDF, some with a terms page.

`bundle_pdf()` also builds the ~1,000-page PDFs used by the evaluation's large-file benchmark.
All names are fictional.
"""
from __future__ import annotations

import argparse
import json
import random
import shutil
from decimal import Decimal
from pathlib import Path

from . import generate_samples as gs


def bundle_pdf(invs: list[gs.Inv], path: Path, rng: random.Random, templates: list[str],
               terms_every: int = 0) -> list[dict]:
    """Several invoices in one PDF. Every `terms_every`-th invoice gets an extra terms page
    (no invoice number on it), so splitting has to keep multi-page invoices together.
    Returns [{invoice_number, first_page, last_page}]."""
    c, size = gs._canvas(path)
    real_save = c.save
    c.save = c.showPage  # the templates end with save(); here that just ends the page
    original = gs._canvas
    gs._canvas = lambda _p: (c, size)
    layout, page = [], 0
    try:
        for k, inv in enumerate(invs):
            gs.PDF_TEMPLATES[templates[k % len(templates)]](inv, path)
            page += 1
            first = page
            if terms_every and k % terms_every == terms_every - 1:
                gs._font(c, True, 12); c.drawString(50, size[1] - 60, "Terms and conditions")
                gs._font(c, False, 9)
                for j, line in enumerate(["Payment is due by the date shown on the invoice.",
                                          "Late payments may incur a charge of 1.5% per month.",
                                          "Please quote the invoice number with your remittance."]):
                    c.drawString(50, size[1] - 90 - j * 14, line)
                c.showPage()
                page += 1
            layout.append({"invoice_number": inv.number, "first_page": first, "last_page": page})
    finally:
        gs._canvas = original
    real_save()
    return layout


def ledger_xlsx(rows: list[dict], path: Path) -> None:
    from openpyxl import Workbook

    wb = Workbook(); ws = wb.active; ws.title = "Payables"
    ws.append(["Accounts payable ledger"]); ws.append([])
    ws.append(["Invoice No", "Supplier", "Invoice Date", "Currency", "Amount"])
    for r in rows:
        ws.append([r["number"], r["vendor"], r["date"], r["currency"], float(r["total"])])
    wb.save(path)


def build(out: Path, seed: int = 11) -> dict:
    rng = random.Random(seed)
    if out.exists():
        shutil.rmtree(out)
    (out / "invoices").mkdir(parents=True)
    (out / "references").mkdir()
    templates = ["classic", "modern", "minimal", "european", "receipt", "classic"]
    invs = [gs.random_invoice(rng, "EUR" if t == "european" else None) for t in templates]
    for i, (inv, t) in enumerate(zip(invs, templates), start=1):
        gs.PDF_TEMPLATES[t](inv, out / "invoices" / f"invoice_{i}_{t}.pdf")

    # supplier statements: invoice 1 identical, invoice 2 with one line priced differently
    gs.pdf_minimal(invs[0], out / "references" / "statement_1.pdf")
    changed = gs.Inv(**{**invs[1].__dict__, "items": [gs.Item(it.description, it.quantity, it.unit_price)
                                                       for it in invs[1].items]})
    changed.items[0].unit_price += Decimal("5.00")
    gs.pdf_minimal(changed, out / "references" / "statement_2.pdf")
    # accounting export of invoice 4
    gs.csv_export(invs[3], out / "references" / "export_4.csv")
    # ledger: invoices 1-4 (invoice 3 with a wrong amount) + one never-received invoice
    rows = [{"number": inv.number, "vendor": inv.vendor, "date": inv.issued.isoformat(), "currency": inv.currency,
             "total": inv.total} for inv in invs[:4]]
    rows[2]["total"] = invs[2].total + Decimal("50.00")
    ghost = gs.random_invoice(rng)
    rows.append({"number": ghost.number, "vendor": ghost.vendor, "date": ghost.issued.isoformat(),
                 "currency": ghost.currency, "total": ghost.total})
    ledger_xlsx(rows, out / "references" / "ledger.xlsx")

    # a bundle: 8 invoices in one PDF, every third with a terms page
    binvs = [gs.random_invoice(rng) for _ in range(8)]
    layout = bundle_pdf(binvs, out / "bundle_8_invoices.pdf", rng, ["classic", "modern", "minimal", "receipt"],
                        terms_every=3)

    manifest = {
        "invoices": [{"file": f"invoices/invoice_{i}_{t}.pdf", "invoice_number": inv.number,
                      "total": str(inv.total)} for i, (inv, t) in enumerate(zip(invs, templates), start=1)],
        "references": {
            "references/statement_1.pdf": {"checks": 1, "expected": "match"},
            "references/statement_2.pdf": {"checks": 2, "expected": "mismatch",
                                           "differs": ["subtotal", "tax", "total", "line_items"]},
            "references/export_4.csv": {"checks": 4, "expected": "match"},
            "references/ledger.xlsx": {"expected_rows": {"matched": 3, "mismatch": 1, "missing": 1},
                                       "not_in_ledger": [5, 6], "wrong_total_invoice": 3,
                                       "missing_invoice_number": ghost.number},
        },
        "bundle": {"file": "bundle_8_invoices.pdf", "pages": layout[-1]["last_page"], "invoices": layout,
                   "truth": [b.truth() for b in binvs]},
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str))
    return manifest


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(__file__).resolve().parents[2] / "samples" / "crosscheck"))
    ap.add_argument("--seed", type=int, default=11)
    a = ap.parse_args()
    m = build(Path(a.out), a.seed)
    print(f"wrote cross-check samples and a {m['bundle']['pages']}-page bundle to {a.out}")


if __name__ == "__main__":
    main()
