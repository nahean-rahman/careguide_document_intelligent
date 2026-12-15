import io

from eval.generate_samples import PDF_TEMPLATES, csv_export


def _pdf_bytes(inv, tmp_dir, template="classic"):
    p = tmp_dir / f"{template}.pdf"
    PDF_TEMPLATES[template](inv, p)
    return p.read_bytes()


def upload(client, name, data, ctype="application/pdf"):
    r = client.post("/api/documents", files=[("files", (name, io.BytesIO(data), ctype))])
    assert r.status_code == 202, r.text
    return r.json()[0]


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"


def test_upload_process_and_get_json(client, sample_invoice, tmp_dir):
    res = upload(client, "a.pdf", _pdf_bytes(sample_invoice, tmp_dir))
    assert res["job_id"]
    job = client.get(f"/api/jobs/{res['job_id']}").json()
    assert job["status"] == "processed" and job["document_id"] == res["document_id"]

    doc = client.get(f"/api/documents/{res['document_id']}").json()
    assert doc["status"] == "processed" and doc["parse_method"] == "pdf-text"
    inv = doc["invoice"]
    assert inv["invoice_number"] == "INV-2024-0042" and inv["is_valid"] is True
    assert len(inv["line_items"]) == 3

    data = client.get(f"/api/documents/{res['document_id']}/json").json()
    assert data["total"] == str(sample_invoice.total) and data["invoice_date"] == "2024-03-15"
    assert data["validation"]["is_valid"] is True

    listing = client.get("/api/documents").json()
    assert listing[0]["id"] == res["document_id"] and listing[0]["vendor_name"].startswith("Brightpath")

    f = client.get(f"/api/documents/{res['document_id']}/file")
    assert f.status_code == 200 and f.content.startswith(b"%PDF")


def test_multiple_files_and_duplicate_detection(client, sample_invoice, tmp_dir):
    pdf = _pdf_bytes(sample_invoice, tmp_dir)
    csv_path = tmp_dir / "same.csv"
    csv_export(sample_invoice, csv_path)
    r = client.post("/api/documents", files=[
        ("files", ("orig.pdf", io.BytesIO(pdf), "application/pdf")),
        ("files", ("copy.pdf", io.BytesIO(pdf), "application/pdf")),
        ("files", ("export.csv", io.BytesIO(csv_path.read_bytes()), "text/csv")),
    ])
    assert r.status_code == 202 and len(r.json()) == 3
    orig, copy, export = r.json()
    c = client.get(f"/api/documents/{copy['document_id']}").json()
    assert c["status"] == "needs_review"
    assert c["invoice"]["duplicate_of_id"] == orig["document_id"]
    assert "SHA-256" in c["invoice"]["duplicate_reason"]
    e = client.get(f"/api/documents/{export['document_id']}").json()
    assert e["invoice"]["duplicate_of_id"] == orig["document_id"]
    assert any(i["code"] == "possible_duplicate" for i in e["invoice"]["validation_issues"])


def test_corrections_are_saved_with_history(client, sample_invoice, tmp_dir):
    sample_invoice.total_override = sample_invoice.total + 5  # wrong total on the document
    res = upload(client, "bad.pdf", _pdf_bytes(sample_invoice, tmp_dir))
    doc = client.get(f"/api/documents/{res['document_id']}").json()
    assert doc["status"] == "needs_review"
    assert any(i["code"] == "total_mismatch" for i in doc["invoice"]["validation_issues"])

    fixed = str(sample_invoice.subtotal + sample_invoice.tax)
    r = client.patch(f"/api/documents/{res['document_id']}/invoice",
                     json={"fields": {"total": fixed, "vendor_name": "Brightpath Medical"}, "corrected_by": "qa", "note": "typo"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "reviewed" and body["invoice"]["is_valid"] and body["invoice"]["reviewed"]
    assert body["invoice"]["confidence"]["total"] == 1.0

    hist = client.get(f"/api/documents/{res['document_id']}/history").json()
    assert {h["field"] for h in hist} == {"total", "vendor_name"}
    total_change = next(h for h in hist if h["field"] == "total")
    assert total_change["new_value"] == fixed and total_change["corrected_by"] == "qa"

    items = body["invoice"]["line_items"]
    items[0]["description"] = "Home nursing visit (weekend)"
    r = client.patch(f"/api/documents/{res['document_id']}/invoice",
                     json={"line_items": [{k: it[k] for k in ("description", "quantity", "unit_price", "amount")} for it in items]})
    assert r.json()["invoice"]["line_items"][0]["description"] == "Home nursing visit (weekend)"
    assert len(client.get(f"/api/documents/{res['document_id']}/history").json()) == 3


def test_correction_validation_errors(client, sample_invoice, tmp_dir):
    res = upload(client, "a.pdf", _pdf_bytes(sample_invoice, tmp_dir))
    url = f"/api/documents/{res['document_id']}/invoice"
    assert client.patch(url, json={"fields": {"total": "abc"}}).status_code == 422
    assert client.patch(url, json={"fields": {"nonsense": 1}}).status_code == 422


def test_search_modes(client, sample_invoice, tmp_dir):
    upload(client, "a.pdf", _pdf_bytes(sample_invoice, tmp_dir))
    other = sample_invoice
    other.vendor, other.number = "Sunrise Physio Clinic", "SP-9"
    other.items = other.items[:1]
    other.items[0].description = "Physiotherapy session"
    upload(client, "b.pdf", _pdf_bytes(other, tmp_dir, "minimal"))

    kw = client.get("/api/search", params={"q": "INV-2024-0042", "mode": "keyword"}).json()["results"]
    assert kw and kw[0]["invoice_number"] == "INV-2024-0042"
    kw = client.get("/api/search", params={"q": "physiotherapy", "mode": "keyword"}).json()["results"]
    assert [r["vendor_name"] for r in kw] == ["Sunrise Physio Clinic"]
    assert kw[0]["snippet"] and "<mark>" in kw[0]["snippet"]
    sem = client.get("/api/search", params={"q": "physiotherapy session invoice", "mode": "semantic"}).json()["results"]
    assert len(sem) == 2 and sem[0]["vendor_name"] == "Sunrise Physio Clinic"
    hyb = client.get("/api/search", params={"q": "Sunrise physiotherapy"}).json()
    assert hyb["mode"] == "hybrid" and hyb["results"][0]["vendor_name"] == "Sunrise Physio Clinic"


def test_rejects_bad_uploads(client):
    r = client.post("/api/documents", files=[("files", ("x.docx", io.BytesIO(b"hello"), "application/msword"))])
    assert r.status_code == 415
    r = client.post("/api/documents", files=[("files", ("x.pdf", io.BytesIO(b""), "application/pdf"))])
    assert r.status_code == 400


def test_corrupt_file_marks_failed(client):
    res = upload(client, "broken.pdf", b"%PDF-1.4 not really a pdf")
    doc = client.get(f"/api/documents/{res['document_id']}").json()
    assert doc["status"] == "failed" and doc["error"]


def test_reprocess_and_delete(client, sample_invoice, tmp_dir):
    res = upload(client, "a.pdf", _pdf_bytes(sample_invoice, tmp_dir))
    r = client.post(f"/api/documents/{res['document_id']}/reprocess")
    assert r.status_code == 202
    assert client.get(f"/api/documents/{res['document_id']}").json()["status"] == "processed"
    assert client.delete(f"/api/documents/{res['document_id']}").status_code == 204
    assert client.get(f"/api/documents/{res['document_id']}").status_code == 404
    assert client.get("/api/jobs/nope").status_code == 404


def test_stats(client, sample_invoice, tmp_dir):
    upload(client, "a.pdf", _pdf_bytes(sample_invoice, tmp_dir))
    s = client.get("/api/stats").json()
    assert s["documents"] == 1 and s["by_status"]["processed"] == 1


def test_preview(client, sample_invoice, tmp_dir):
    res = upload(client, "a.pdf", _pdf_bytes(sample_invoice, tmp_dir))
    r = client.get(f"/api/documents/{res['document_id']}/preview?page=1")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content[:4] == b"\x89PNG"


# ---- regressions found in QA -------------------------------------------------------------------
def test_reprocess_keeps_correction_history(client, sample_invoice, tmp_dir):
    res = upload(client, "a.pdf", _pdf_bytes(sample_invoice, tmp_dir))
    url = f"/api/documents/{res['document_id']}"
    client.patch(f"{url}/invoice", json={"fields": {"vendor_name": "Renamed Vendor"}})
    assert client.post(f"{url}/reprocess").status_code == 202
    hist = client.get(f"{url}/history").json()
    assert [h["field"] for h in hist][:2] == ["reprocessed", "vendor_name"]
    doc = client.get(url).json()
    assert doc["status"] == "processed" and doc["invoice"]["reviewed"] is False
    assert doc["invoice"]["vendor_name"].startswith("Brightpath") and len(doc["invoice"]["line_items"]) == 3


def test_rejected_batch_stores_nothing(client, sample_invoice, tmp_dir):
    r = client.post("/api/documents", files=[
        ("files", ("good.pdf", io.BytesIO(_pdf_bytes(sample_invoice, tmp_dir)), "application/pdf")),
        ("files", ("bad.docx", io.BytesIO(b"x"), "application/msword")),
    ])
    assert r.status_code == 415
    assert client.get("/api/documents").json() == []


def test_upload_size_limit(client, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "max_upload_mb", 1)
    r = client.post("/api/documents", files=[("files", ("big.pdf", io.BytesIO(b"%PDF" + b"0" * (2 * 1024 * 1024)), "application/pdf"))])
    assert r.status_code == 413 and client.get("/api/documents").json() == []


def test_original_is_not_flagged_as_duplicate_of_later_copy(client, sample_invoice, tmp_dir):
    pdf = _pdf_bytes(sample_invoice, tmp_dir)
    orig = upload(client, "orig.pdf", pdf)["document_id"]
    copy = upload(client, "copy.pdf", pdf)["document_id"]
    # saving a correction on the original re-runs the duplicate check: it must not point at the later copy
    r = client.patch(f"/api/documents/{orig}/invoice", json={"fields": {"bill_to": "Riverside Clinic"}})
    assert r.json()["invoice"]["duplicate_of_id"] is None and r.json()["status"] == "reviewed"
    assert client.get(f"/api/documents/{copy}").json()["invoice"]["duplicate_of_id"] == orig


def test_corrupt_image_preview_is_422_and_error_is_friendly(client):
    res = upload(client, "broken.png", b"\x89PNG not really", "image/png")
    doc = client.get(f"/api/documents/{res['document_id']}").json()
    assert doc["status"] == "failed"
    assert doc["error"].startswith("The file could not be opened as an image")
    assert "/" not in doc["error"]  # no server paths leaked
    assert client.get(f"/api/documents/{res['document_id']}/preview").status_code == 422


def test_reviewer_can_dismiss_a_false_duplicate(client, sample_invoice, tmp_dir):
    data = _pdf_bytes(sample_invoice, tmp_dir)
    first = upload(client, "orig.pdf", data)["document_id"]
    second = upload(client, "copy.pdf", data)["document_id"]
    doc = client.get(f"/api/documents/{second}").json()
    assert doc["invoice"]["duplicate_of_id"] == first and doc["status"] == "needs_review"
    # dismissing is refused on an invoice that is not flagged
    assert client.patch(f"/api/documents/{first}/invoice", json={"not_duplicate": True}).status_code == 409

    r = client.patch(f"/api/documents/{second}/invoice", json={"not_duplicate": True, "corrected_by": "ana"})
    assert r.status_code == 200, r.text
    doc = r.json()
    assert doc["invoice"]["duplicate_of_id"] is None and doc["status"] == "reviewed"
    hist = client.get(f"/api/documents/{second}/history").json()
    assert hist[0]["field"] == "duplicate_dismissed" and hist[0]["corrected_by"] == "ana"
    # the decision survives a re-run of extraction
    assert client.post(f"/api/documents/{second}/reprocess").status_code == 202
    assert client.get(f"/api/documents/{second}").json()["invoice"]["duplicate_of_id"] is None
