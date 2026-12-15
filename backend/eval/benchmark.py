"""End-to-end benchmark: every file goes through the real upload API, job pipeline and Postgres.

    DATABASE_URL=postgresql+psycopg://careguide:careguide@localhost:5432/careguide_bench \
        python -m eval.benchmark                # all phases, writes docs/benchmark.md + .json

Unlike eval/evaluate.py, which scores extraction accuracy by calling the extractor directly,
this measures what a user of the running system gets: processing time per document and per
page (as recorded by the pipeline), document success and failure rates, cross verification
results, and how long PDFs of about 1,000 pages take and how much memory they need.

Each phase runs in its own Python process so its peak memory is measured on its own.
Jobs run in-process (JOB_MODE=sync), one at a time, so timings are per job, not throughput
with several workers.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import random
import resource
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PHASES = ["corpus", "failures", "crosscheck", "large", "scanned"]


def _setup_env(embedding: str) -> None:
    os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://careguide:careguide@localhost:5432/careguide_bench")
    os.environ["JOB_MODE"] = "sync"
    os.environ["LLM_PROVIDER"] = "none"
    os.environ["EMBEDDING_BACKEND"] = embedding
    os.environ["STORE_FILES_IN_DB"] = "false"
    os.environ["MAX_UPLOAD_MB"] = "500"
    os.environ["STORAGE_DIR"] = tempfile.mkdtemp(prefix="careguide-bench-")


def _client():
    from fastapi.testclient import TestClient
    from sqlalchemy import text

    from app.db import engine, init_db
    from app.main import app

    init_db()
    with engine.begin() as c:
        c.execute(text("TRUNCATE corrections, line_items, invoices, ledger_entries, documents CASCADE"))
    return TestClient(app)


def _upload(client, name: str, data: bytes, role: str = "invoice") -> tuple[int, dict | None, float]:
    t0 = time.perf_counter()
    r = client.post("/api/documents", data={"role": role}, files=[("files", (name, data, "application/octet-stream"))])
    wall = time.perf_counter() - t0
    if r.status_code != 202:
        return r.status_code, {"detail": r.json().get("detail")}, wall
    doc = client.get(f"/api/documents/{r.json()[0]['document_id']}").json()
    return r.status_code, doc, wall


def _peak_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def _pcts(xs: list[float]) -> dict:
    xs = sorted(xs)
    if not xs:
        return {}
    q = lambda p: xs[min(len(xs) - 1, round(p * (len(xs) - 1)))]  # noqa: E731
    return {"n": len(xs), "mean": statistics.fmean(xs), "p50": q(0.5), "p95": q(0.95), "max": xs[-1]}


# ------------------------------------------------------------------ phases
def phase_corpus(client) -> dict:
    """The 68 labelled invoices (dev + held-out) plus the cross-check invoices, one upload each."""
    files = []
    for d in ("samples", "samples_holdout"):
        m = json.loads((ROOT / d / "manifest.json").read_text())
        files += [(e["format"], ROOT / d / "files" / e["file"], not e["expected_valid"] or bool(e["expected_duplicate_of"]))
                  for e in m["files"]]
    files += [("pdf-text", p, False) for p in sorted((ROOT / "samples" / "crosscheck" / "invoices").glob("*.pdf"))]
    rows = []
    for fmt, p, expect_flag in files:
        code, doc, wall = _upload(client, p.name, p.read_bytes())
        rows.append({"file": p.name, "format": fmt, "http": code, "status": doc.get("status"),
                     "error": doc.get("error"), "pages": doc.get("page_count") or 1,
                     "ms": doc.get("processing_ms"), "wall_s": round(wall, 3), "expect_flag": expect_flag})
    return {"rows": rows}


def _corrupt_files() -> list[tuple[str, bytes, str]]:
    from openpyxl import Workbook

    good = (ROOT / "samples" / "files").glob("*.pdf")
    pdf = next(iter(sorted(good))).read_bytes()
    wb = Workbook(); wb.active.append(["hello"]); buf = io.BytesIO(); wb.save(buf)
    rng = random.Random(3)
    return [
        ("truncated.pdf", pdf[: len(pdf) // 3], "PDF cut off a third of the way through"),
        ("not_really.pdf", b"%PDF-1.4\n" + bytes(rng.randrange(256) for _ in range(4000)), "PDF header, random body"),
        ("noise.png", b"\x89PNG\r\n\x1a\n" + bytes(rng.randrange(256) for _ in range(4000)), "PNG header, random body"),
        ("blank.png", _blank_png(), "a blank white image (no text)"),
        ("empty.csv", b"", "empty file"),
        ("one_cell.xlsx", buf.getvalue(), "spreadsheet with one word in it"),
        ("notes.docx", b"PK\x03\x04 not an invoice", "unsupported type"),
    ]


def _blank_png() -> bytes:
    from PIL import Image

    buf = io.BytesIO(); Image.new("L", (1200, 1600), 255).save(buf, "PNG"); return buf.getvalue()


def phase_failures(client) -> dict:
    """Files that cannot be read: each must end as rejected (4xx) or failed / needs_review, never crash."""
    rows = []
    for name, data, what in _corrupt_files():
        code, doc, _ = _upload(client, name, data)
        rows.append({"file": name, "what": what, "http": code,
                     "status": doc.get("status") if code == 202 else "rejected at upload",
                     "message": (doc.get("error") if code == 202 else doc.get("detail")) or "",
                     "issues": [i["code"] for i in ((doc.get("invoice") or {}).get("validation_issues") or [])] if code == 202 else []})
    health = client.get("/api/health").status_code
    return {"rows": rows, "api_healthy_after": health == 200}


def phase_crosscheck(client) -> dict:
    base = ROOT / "samples" / "crosscheck"
    m = json.loads((base / "manifest.json").read_text())
    ids = {}
    for i, inv in enumerate(m["invoices"], start=1):
        ids[i] = _upload(client, Path(inv["file"]).name, (base / inv["file"]).read_bytes())[1]["id"]
    refs = {}
    for name in m["references"]:
        refs[name] = _upload(client, Path(name).name, (base / name).read_bytes(), role="reference")[1]["id"]
    out = []
    for name, exp in m["references"].items():
        if "checks" in exp:
            inv = client.get(f"/api/documents/{ids[exp['checks']]}").json()["invoice"]
            hit = [c for c in inv["cross_checks"] if c["source_document_id"] == refs[name]]
            got = hit[0]["status"] if hit else "not compared"
            diff = sorted({f["field"] for f in hit[0]["fields"] if not f["ok"]}
                          | ({"line_items"} if hit and hit[0]["line_items"] and hit[0]["line_items"]["mismatched"] else set())) if hit else []
            out.append({"check": f"invoice {exp['checks']} vs {Path(name).name}", "expected": exp["expected"],
                        "expected_diff": exp.get("differs", []), "got": got, "got_diff": diff,
                        "ok": got == exp["expected"] and set(diff) == set(exp.get("differs", []))})
        else:
            rec = client.get(f"/api/documents/{refs[name]}/reconciliation").json()
            want = {**exp["expected_rows"], "not_in_ledger": len(exp["not_in_ledger"])}
            out.append({"check": f"reconcile {Path(name).name}", "expected": want, "got": rec["summary"],
                        "ok": rec["summary"] == want})
    return {"rows": out}


def _bundle(n_invoices: int, path: Path, terms_every: int, seed: int) -> dict:
    from eval import generate_crosscheck as gc
    from eval import generate_samples as gs

    rng = random.Random(seed)
    invs = [gs.random_invoice(rng) for _ in range(n_invoices)]
    t0 = time.perf_counter()
    layout = gc.bundle_pdf(invs, path, rng, ["classic", "modern", "minimal", "receipt", "european"], terms_every)
    return {"layout": layout, "generate_s": time.perf_counter() - t0}


def _bundle_result(client, path: Path, layout: list[dict]) -> dict:
    data = path.read_bytes()
    rss0 = _peak_mb()
    code, doc, wall = _upload(client, path.name, data)
    kids = doc.get("children", [])
    details = [client.get(f"/api/documents/{k['id']}").json() for k in kids]
    child_ms = [d["processing_ms"] for d in details if d.get("processing_ms") is not None]
    split_ok = [(k["page_start"], k["page_end"]) for k in kids] == [(x["first_page"], x["last_page"]) for x in layout]
    numbers_ok = sum(1 for k, x in zip(kids, layout) if (k["invoice_number"] or "") == x["invoice_number"])
    statuses = {}
    for d in details:
        statuses[d["status"]] = statuses.get(d["status"], 0) + 1
    return {"file": path.name, "size_mb": round(len(data) / 2**20, 2), "pages": doc.get("page_count"),
            "http": code, "status": doc.get("status"), "invoices_expected": len(layout), "invoices_found": len(kids),
            "split_exact": split_ok, "invoice_numbers_correct": numbers_ok,
            "parse_and_split_s": (doc.get("processing_ms") or 0) / 1000,
            "children_total_s": sum(child_ms) / 1000, "child_ms": _pcts(child_ms),
            "end_to_end_s": round(wall, 1), "child_statuses": statuses,
            "peak_rss_mb": round(_peak_mb(), 1), "rss_before_mb": round(rss0, 1)}  # rss before = after start-up


def build_inputs(out: Path) -> None:
    """The large test files, built in the parent process so their generation doesn't count in a phase's memory.
    large: about 1,000 pages, 500 invoices each followed by a terms page.
    scanned: 10 invoices (13 pages) rasterised to images, so every page needs OCR."""
    from pdf2image import convert_from_path
    from PIL import ImageFilter

    b = _bundle(500, out / "bundle_1000_pages.pdf", terms_every=1, seed=1000)
    (out / "bundle_1000_pages.json").write_text(json.dumps(b["layout"]))
    b = _bundle(10, out / "src.pdf", terms_every=3, seed=77)
    pages = [p.convert("L").filter(ImageFilter.GaussianBlur(0.5)) for p in convert_from_path(str(out / "src.pdf"), dpi=150)]
    pages[0].save(out / "scanned_bundle.pdf", "PDF", resolution=150, save_all=True, append_images=pages[1:])
    (out / "scanned_bundle.json").write_text(json.dumps(b["layout"]))


def _prebuilt(client, stem: str) -> dict:
    d = Path(os.environ["BENCH_INPUTS"])
    return _bundle_result(client, d / f"{stem}.pdf", json.loads((d / f"{stem}.json").read_text()))


def phase_large(client) -> dict:
    return _prebuilt(client, "bundle_1000_pages")


def phase_scanned(client) -> dict:
    return _prebuilt(client, "scanned_bundle")


def run_phase(name: str, embedding: str) -> dict:
    _setup_env(embedding)
    with _client() as client:
        t0 = time.perf_counter()
        res = globals()[f"phase_{name}"](client)
        res["phase_s"] = round(time.perf_counter() - t0, 1)
        res["peak_rss_mb"] = round(_peak_mb(), 1)
    return res


# ------------------------------------------------------------------ report
def summarize(r: dict) -> dict:
    rows = r["corpus"]["rows"]
    ok = [x for x in rows if x["status"] in ("processed", "needs_review", "reviewed")]
    failed = [x for x in rows if x not in ok]
    ms = [x["ms"] for x in rows if x["ms"] is not None]
    per_page = [x["ms"] / x["pages"] for x in rows if x["ms"] is not None]
    by_fmt: dict[str, list] = {}
    for x in rows:
        by_fmt.setdefault(x["format"], []).append(x)
    return {
        "documents": len(rows), "succeeded": len(ok), "failed": len(failed),
        "success_rate": len(ok) / len(rows), "failure_rate": len(failed) / len(rows),
        "needs_review": sum(1 for x in rows if x["status"] == "needs_review"),
        "needs_review_expected": sum(1 for x in rows if x["status"] == "needs_review" and x["expect_flag"]),
        "flag_expected": sum(1 for x in rows if x["expect_flag"]),
        "ms_per_doc": _pcts(ms), "ms_per_page": _pcts(per_page),
        "by_format": {k: {"docs": len(v), "ms": _pcts([x["ms"] for x in v if x["ms"] is not None]),
                          "failed": sum(1 for x in v if x["status"] not in ("processed", "needs_review", "reviewed"))}
                      for k, v in sorted(by_fmt.items())},
        "failed_files": [{"file": x["file"], "error": x["error"]} for x in failed],
    }


from eval.evaluate import FORMAT_LABELS as FORMAT  # noqa: E402


def render(r: dict, s: dict, env: dict) -> str:
    f = lambda d, k: f"{d[k] / 1000:.2f} s" if d else "—"  # noqa: E731
    big, scan = r["large"], r["scanned"]
    L = ["## End-to-end benchmark: speed, success and failure rates", "",
         "Generated by `python -m eval.benchmark` (backend/eval/benchmark.py). Every file below was uploaded through "
         "the real API (`POST /api/documents`), processed by the same job code the deployed app runs, and stored "
         "in Postgres; times are the `processing_ms` the pipeline records for each document (parse, OCR, extraction, "
         "validation, duplicate check, cross verification, search indexing), not estimates. "
         f"Machine: {env['cpus']} vCPU, embeddings `{env['embedding']}`, no LLM, one job at a time, "
         f"{env['ocr_workers']} pages OCR'd at once.", "",
         "### Document success and failure rate", "",
         f"- **{s['documents']} real-format documents** (68 labelled invoices from `samples/` and `samples_holdout/` "
         f"plus 6 from `samples/crosscheck/`): **{s['succeeded']} succeeded ({pct(s['success_rate'])}), "
         f"{s['failed']} failed ({pct(s['failure_rate'])})**. Succeeded = extracted and stored; "
         f"{s['needs_review']} of those were routed to *Needs review* because a check found a problem: "
         f"{s['needs_review_expected']} of the {s['flag_expected']} invoices the set marks as broken (wrong totals) "
         f"or duplicates, and {s['needs_review'] - s['needs_review_expected']} others (OCR misreads that the "
         "checks caught, see the accuracy sections).",
         ]
    if s["failed_files"]:
        L += [f"  - failed: " + "; ".join(f"`{x['file']}` ({x['error']})" for x in s["failed_files"])]
    fr = r["failures"]
    L += [f"- **{len(fr['rows'])} unreadable files** (below) were all handled without a crash: each was either "
          "refused at upload with a message, marked *Failed* with the reason, or kept for review with the problem "
          f"listed. API still healthy afterwards: {'yes' if fr['api_healthy_after'] else 'NO'}.", "",
          "| File | What it is | Result | Message / issues |", "|---|---|---|---|"]
    for x in fr["rows"]:
        msg = x["message"] or ", ".join(x["issues"])
        L.append(f"| `{x['file']}` | {x['what']} | {x['status']} | {msg[:110]} |")
    L += ["", "### Processing time", "",
          f"Per document: mean {f(s['ms_per_doc'], 'mean')}, median {f(s['ms_per_doc'], 'p50')}, "
          f"p95 {f(s['ms_per_doc'], 'p95')}, slowest {f(s['ms_per_doc'], 'max')}. "
          f"Per page: median {f(s['ms_per_page'], 'p50')}, p95 {f(s['ms_per_page'], 'p95')}.", "",
          "| Format | Docs | Failed | Median per doc | p95 per doc |", "|---|---|---|---|---|"]
    for k, v in s["by_format"].items():
        L.append(f"| {FORMAT.get(k, k)} | {v['docs']} | {v['failed']} | {f(v['ms'], 'p50')} | {f(v['ms'], 'p95')} |")
    L += ["", "### Large PDFs (about 1,000 pages)", "",
          "A PDF of many invoices is read one page at a time (each page is released after its text is taken, and "
          "only pages without a text layer are rasterised for OCR), split into one document per invoice where the "
          "invoice number changes (pages without one, such as terms pages, stay with the invoice before them), and "
          "each invoice is then processed as its own job. Progress (page x of y) is saved as it goes and shown in "
          "the UI.", "",
          "| | 1,000-page text PDF | Scanned PDF (OCR on every page) |", "|---|---|---|"]
    for label, key, fmt in [("File size", "size_mb", "{} MB"), ("Pages", "pages", "{}"),
                            ("Invoices in the file / found", None, None),
                            ("Split exactly at the right pages", "split_exact", "{}"),
                            ("Invoice numbers correct", "invoice_numbers_correct", None),
                            ("Read + split (all pages)", "parse_and_split_s", "{:.1f} s"),
                            ("Extracting the invoices (sum of jobs)", "children_total_s", "{:.1f} s"),
                            ("Upload to last invoice done", "end_to_end_s", "{:.1f} s"),
                            ("Memory after start-up (API, models)", "rss_before_mb", "{:.0f} MB"),
                            ("Peak memory of the process", "peak_rss_mb", "{:.0f} MB")]:
        cells = []
        for d in (big, scan):
            if key is None:
                cells.append(f"{d['invoices_expected']} / {d['invoices_found']}")
            elif key == "invoice_numbers_correct":
                cells.append(f"{d[key]} / {d['invoices_expected']}")
            elif key == "split_exact":
                cells.append("yes" if d[key] else "no")
            else:
                cells.append(fmt.format(d[key]))
        L.append(f"| {label} | {cells[0]} | {cells[1]} |")
    pps = big["pages"] / big["parse_and_split_s"] if big["parse_and_split_s"] else 0
    ocr_pp = scan["parse_and_split_s"] / scan["pages"] if scan["pages"] else 0
    L += ["", f"Reading a text PDF runs at about **{pps:.0f} pages/s**; a scanned page takes about **{ocr_pp:.1f} s** "
          "of OCR. So a 1,000-page scanned PDF would need roughly "
          f"{ocr_pp * 1000 / 60:.0f} minutes to read. Scanned pages of one file are OCR'd {env['ocr_workers']} at a "
          "time (`OCR_WORKERS`, one Tesseract process each), and the invoices a file is split into are separate "
          "jobs, so extra RQ workers (`docker compose up --scale worker=N`) process those in parallel too. "
          "Per page of the 1,000-page text PDF, "
          f"the whole run took {big['end_to_end_s'] / big['pages'] * 1000:.0f} ms. Memory stays flat because pages "
          "are not held in memory: the 1,000-page file needed "
          f"{big['peak_rss_mb'] - big['rss_before_mb']:.0f} MB more than the idle process (API, embedding model, "
          "test client).", "",
          "### Cross verification", "",
          "From `samples/crosscheck/` (built by `eval/generate_crosscheck.py`, expectations in its manifest):", "",
          "| Check | Expected | Got | Correct |", "|---|---|---|---|"]
    for x in r["crosscheck"]["rows"]:
        exp = x["expected"] if isinstance(x["expected"], str) else ", ".join(f"{k} {v}" for k, v in x["expected"].items())
        got = x["got"] if isinstance(x["got"], str) else ", ".join(f"{k} {v}" for k, v in x["got"].items())
        if x.get("expected_diff"):
            exp += f" ({', '.join(x['expected_diff'])})"
        if x.get("got_diff"):
            got += f" ({', '.join(x['got_diff'])})"
        L.append(f"| {x['check']} | {exp} | {got} | {'yes' if x['ok'] else 'NO'} |")
    return "\n".join(L) + "\n"


def pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", choices=PHASES)
    ap.add_argument("--embedding", default="onnx" if (ROOT / "backend" / "models" / "all-MiniLM-L6-v2-onnx").exists() else "hash")
    ap.add_argument("--report", default=str(ROOT / "docs" / "benchmark.md"))
    ap.add_argument("--json", default=str(ROOT / "docs" / "benchmark_results.json"))
    a = ap.parse_args()
    if a.phase:  # child process: print one phase's result as JSON
        print("@@RESULT@@" + json.dumps(run_phase(a.phase, a.embedding), default=str))
        return
    inputs = Path(tempfile.mkdtemp(prefix="careguide-bench-inputs-"))
    build_inputs(inputs)
    os.environ["BENCH_INPUTS"] = str(inputs)
    results = {}
    for ph in PHASES:
        t0 = time.time()
        out = subprocess.run([sys.executable, "-m", "eval.benchmark", "--phase", ph, "--embedding", a.embedding],
                             capture_output=True, text=True, cwd=Path(__file__).resolve().parents[1])
        line = [x for x in out.stdout.splitlines() if x.startswith("@@RESULT@@")]
        if out.returncode or not line:
            sys.exit(f"phase {ph} failed:\n{out.stdout[-3000:]}\n{out.stderr[-3000:]}")
        results[ph] = json.loads(line[0][len("@@RESULT@@"):])
        print(f"{ph}: done in {time.time() - t0:.0f} s", flush=True)
    s = summarize(results)
    from app.config import get_settings

    env = {"cpus": os.cpu_count(), "embedding": a.embedding,
           "ocr_workers": get_settings().ocr_workers or min(4, os.cpu_count() or 1)}
    Path(a.report).write_text(render(results, s, env))
    Path(a.json).write_text(json.dumps({"summary": s, "env": env, **results}, indent=2, default=str))
    print(f"success {pct(s['success_rate'])}, failure {pct(s['failure_rate'])}; wrote {a.report}")


if __name__ == "__main__":
    main()
