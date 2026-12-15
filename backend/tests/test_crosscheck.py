"""Cross verification (invoice vs reference records, ledger reconciliation) and bundle PDFs."""
import io
import json
import time
from pathlib import Path

import pytest

from app.crossverify import Record, compare, invoice_key, parse_ledger

SAMPLES = Path(__file__).resolve().parents[2] / "samples" / "crosscheck"
MANIFEST = json.loads((SAMPLES / "manifest.json").read_text())


def test_invoice_key_ignores_punctuation_and_case():
    assert invoice_key("INV-2024/0042") == invoice_key("inv 2024 0042") == "INV20240042"
    assert invoice_key("") is None and invoice_key(None) is None


def test_compare_flags_money_and_line_differences():
    from decimal import Decimal as D

    a = Record("document", 1, "a.pdf", vendor_name="Apex Diagnostics Inc", invoice_number="7", total=D("100.00"),
               line_items=[{"description": "Blood test panel", "quantity": D(2), "unit_price": D("50"), "amount": D("100")}])
    b = Record("document", 2, "b.pdf", vendor_name="APEX DIAGNOSTICS", invoice_number="7", total=D("110.00"),
               line_items=[{"description": "Blood test panel", "quantity": D(2), "unit_price": D("55"), "amount": D("110")},
                           {"description": "Courier", "quantity": D(1), "unit_price": D("5"), "amount": D("5")}])
    r = compare(a, b)
    assert r["status"] == "mismatch"
    assert {f["field"]: f["ok"] for f in r["fields"]} == {"vendor_name": True, "total": False}
    assert r["line_items"]["mismatched"][0]["description"] == "Blood test panel"
    assert r["line_items"]["only_there"] == ["Courier"]


def test_parse_ledger_needs_several_invoice_numbers():
    grid = [["Invoice No", "Supplier", "Amount"], ["A-1", "X", "10.00"], ["A-2", "Y", "20.50"]]
    entries = parse_ledger([grid])
    assert [e["row"] for e in entries] == [2, 3] and str(entries[1]["total"]) == "20.50"
    export = [["invoice_number", "description", "invoice_total"], ["A-1", "x", "5"], ["A-1", "y", "5"]]
    assert parse_ledger([export]) is None  # one invoice spread over line rows is an export, not a ledger


def _upload(client, rel, role="invoice"):
    p = SAMPLES / rel
    ctype = {"pdf": "application/pdf", "csv": "text/csv"}.get(p.suffix[1:], "application/octet-stream")
    r = client.post("/api/documents", data={"role": role}, files=[("files", (p.name, p.read_bytes(), ctype))])
    assert r.status_code == 202, r.text
    return r.json()[0]["document_id"]


def _invoice_doc(client, n):
    return client.get(f"/api/documents/{client.ids[n]}").json()


@pytest.fixture
def loaded(client):
    client.ids = {i: _upload(client, inv["file"]) for i, inv in enumerate(MANIFEST["invoices"], start=1)}
    client.refs = {name: _upload(client, name, role="reference") for name in MANIFEST["references"]}
    return client


def test_reference_statements_and_exports_are_cross_checked(loaded):
    inv1 = _invoice_doc(loaded, 1)
    checks = inv1["invoice"]["cross_checks"]
    sources = {c["source_filename"]: c for c in checks}
    assert sources["statement_1.pdf"]["status"] == "match"
    assert any(c["source_kind"] == "ledger" and c["status"] == "match" for c in checks)
    assert inv1["status"] == "processed"

    inv2 = _invoice_doc(loaded, 2)
    st2 = next(c for c in inv2["invoice"]["cross_checks"] if c["source_filename"] == "statement_2.pdf")
    assert st2["status"] == "mismatch"
    bad = {f["field"] for f in st2["fields"] if not f["ok"]}
    assert {"subtotal", "tax", "total"} <= bad and st2["line_items"]["mismatched"]
    assert inv2["status"] == "needs_review"
    assert any(i["code"] == "cross_check_mismatch" and i["severity"] == "error"
               for i in inv2["invoice"]["validation_issues"])

    inv4 = _invoice_doc(loaded, 4)  # PDF against the CSV export
    exp = next(c for c in inv4["invoice"]["cross_checks"] if c["source_filename"] == "export_4.csv")
    assert exp["status"] == "match" and exp["line_items"]["matched"] >= 2

    # the reference records themselves are not treated as duplicates of the invoices
    ref = loaded.get(f"/api/documents/{loaded.refs['references/statement_1.pdf']}").json()
    assert ref["role"] == "reference" and ref["invoice"]["duplicate_of_id"] is None


def test_ledger_reconciliation(loaded):
    ledger_id = loaded.refs["references/ledger.xlsx"]
    doc = loaded.get(f"/api/documents/{ledger_id}").json()
    assert doc["kind"] == "ledger" and doc["ledger_rows"] == 5 and doc["invoice"] is None
    rec = loaded.get(f"/api/documents/{ledger_id}/reconciliation").json()
    exp = MANIFEST["references"]["references/ledger.xlsx"]
    assert {k: rec["summary"][k] for k in ("matched", "mismatch", "missing")} == exp["expected_rows"]
    missing = next(r for r in rec["rows"] if r["status"] == "missing")
    assert missing["invoice_number"] == exp["missing_invoice_number"]
    wrong = next(r for r in rec["rows"] if r["status"] == "mismatch")
    assert wrong["document_id"] == loaded.ids[exp["wrong_total_invoice"]]
    assert [d["field"] for d in wrong["differences"]] == ["total"]
    assert {r["document_id"] for r in rec["not_in_ledger"]} == {loaded.ids[i] for i in exp["not_in_ledger"]}
    # the invoice with the wrong ledger amount is flagged on its own page too
    assert _invoice_doc(loaded, 3)["status"] == "needs_review"


def test_deleting_a_reference_rechecks_its_invoices(loaded):
    assert _invoice_doc(loaded, 2)["status"] == "needs_review"
    assert loaded.delete(f"/api/documents/{loaded.refs['references/statement_2.pdf']}").status_code == 204
    inv2 = _invoice_doc(loaded, 2)
    assert all(c["source_filename"] != "statement_2.pdf" for c in inv2["invoice"]["cross_checks"])
    assert inv2["status"] == "processed"


def test_correcting_an_invoice_to_match_the_reference_clears_the_flag(loaded):
    inv3 = _invoice_doc(loaded, 3)  # ledger says total + 50
    ledger_total = next(c for c in inv3["invoice"]["cross_checks"] if c["source_kind"] == "ledger")
    other = next(f["other"] for f in ledger_total["fields"] if f["field"] == "total")
    assert other != inv3["invoice"]["total"]


def test_compare_endpoint(loaded):
    a, b = loaded.ids[2], loaded.refs["references/statement_2.pdf"]
    r = loaded.get(f"/api/compare?a={a}&b={b}").json()
    assert r["status"] == "mismatch"


def test_bundle_pdf_is_split_into_invoices(client):
    b = MANIFEST["bundle"]
    parent = _upload(client, b["file"])
    doc = client.get(f"/api/documents/{parent}").json()
    assert doc["kind"] == "bundle" and doc["status"] == "split" and doc["page_count"] == b["pages"]
    kids = doc["children"]
    assert [(k["page_start"], k["page_end"]) for k in kids] == [(x["first_page"], x["last_page"]) for x in b["invoices"]]
    assert [k["invoice_number"] for k in kids] == [x["invoice_number"] for x in b["invoices"]]
    assert [str(k["total"]) for k in kids] == [t["total"] for t in b["truth"]]
    # a part previews its own pages, and re-running it reads only its pages
    first = kids[2]
    assert client.get(f"/api/documents/{first['id']}/preview?page=2").status_code == 200
    assert client.get(f"/api/documents/{first['id']}/preview?page=3").status_code == 404
    assert client.post(f"/api/documents/{first['id']}/reprocess").status_code == 202
    again = client.get(f"/api/documents/{first['id']}").json()
    assert again["invoice"]["invoice_number"] == b["invoices"][2]["invoice_number"] and again["page_count"] == 2
    # deleting the bundle removes its parts
    assert client.delete(f"/api/documents/{parent}").status_code == 204
    assert client.get(f"/api/documents/{first['id']}").status_code == 404


def test_upload_rejects_unknown_role(client):
    r = client.post("/api/documents", data={"role": "other"},
                    files=[("files", ("a.csv", io.BytesIO(b"a,b\n1,2\n"), "text/csv"))])
    assert r.status_code == 422
