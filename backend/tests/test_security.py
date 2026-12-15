"""Uploaded files are served with a type derived from what the file was detected as, never the
type the uploader claimed, so a file cannot be made to run as a web page on the app's origin."""
import io


def _put(client, name, data, ctype):
    r = client.post("/api/documents", files=[("files", (name, io.BytesIO(data), ctype))])
    assert r.status_code == 202, r.text
    return r.json()[0]["document_id"]


def test_html_disguised_as_pdf_is_not_served_as_html(client):
    doc = _put(client, "invoice.pdf", b"<html><script>alert(document.domain)</script></html>", "text/html")
    r = client.get(f"/api/documents/{doc}/file")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/pdf")
    assert r.headers["x-content-type-options"] == "nosniff"


def test_image_with_a_spoofed_type_is_served_by_its_extension_or_as_a_download(client):
    doc = _put(client, "scan.png", b"<svg onload=alert(1)>", "image/svg+xml")
    r = client.get(f"/api/documents/{doc}/file")
    assert r.headers["content-type"] == "image/png"
    doc = _put(client, "page.html", b"<script>alert(1)</script>", "image/png")  # accepted as an image by its claimed type
    r = client.get(f"/api/documents/{doc}/file")
    assert r.headers["content-type"] == "application/octet-stream"
    assert r.headers["content-disposition"].startswith("attachment")


def test_spreadsheets_download_and_every_response_has_security_headers(client):
    doc = _put(client, "export.csv", b"invoice_number,total\nA-1,10\n", "text/html")
    r = client.get(f"/api/documents/{doc}/file")
    assert r.headers["content-type"].startswith("text/csv") and r.headers["content-disposition"].startswith("attachment")
    h = client.get("/api/health").headers
    assert h["x-content-type-options"] == "nosniff" and h["x-frame-options"] == "DENY"
    assert h["referrer-policy"] == "no-referrer"


def test_upload_rate_limit_per_client(client, monkeypatch):
    from app.api import routes
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "upload_rate_per_minute", 2)
    routes._recent.clear()
    send = lambda ip: client.post("/api/documents", headers={"X-Forwarded-For": ip},  # noqa: E731
                                  files=[("files", ("a.csv", io.BytesIO(b"invoice_number,total\nA-9,1\n"), "text/csv"))])
    assert [send("1.2.3.4").status_code for _ in range(3)] == [202, 202, 429]
    assert send("5.6.7.8").status_code == 202  # other visitors are not affected
    routes._recent.clear()
