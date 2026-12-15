# CareGuide Document Intelligence

[![CI](https://github.com/nahean-rahman/careguide_document_intelligent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/nahean-rahman/careguide_document_intelligent/actions/workflows/ci.yml)

An AI-powered document intelligence system for invoices (Care Guide AI Engineer assessment, Task 1.3).
Upload invoices as **text PDFs, scanned PDFs, photos/images, Excel or CSV**; a background worker parses them,
extracts the invoice fields and line items into **structured JSON**, **validates the arithmetic**, **detects
duplicates**, **cross-verifies** them against reference records (PDF vs PDF statements and purchase orders,
PDF vs Excel/CSV exports, and a payables **ledger reconciled** row by row), splits **long PDFs of up to ~1,000
pages** into one document per invoice, and indexes everything for **keyword and semantic search**. A Next.js
app lets a reviewer upload, review, correct (with a full edit history), reconcile and search.

**It runs entirely on free, local components. No API key is needed.** Extraction is layout-aware parsing plus
rules; OCR is Tesseract; embeddings are a local `all-MiniLM-L6-v2` model. An LLM is optional: a pluggable
provider interface lets you add Claude (`LLM_PROVIDER=anthropic` + `ANTHROPIC_API_KEY`) or a local Ollama model
(`LLM_PROVIDER=ollama`) later, by environment variable, as a refinement pass on top of the rules.

| | |
|---|---|
| **Live demo** | **https://careguide-document-intelligence.vercel.app** (web on Vercel, API on Render's free plan: after 15 idle minutes the first request takes about a minute while the API wakes up). API docs: https://careguide-api-6qfv.onrender.com/docs |
| **User guide** | [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md): what it is for, step by step use, demo limits |
| Walkthrough video | [`demo/walkthrough.webm`](demo/walkthrough.webm) (recorded by Playwright against the running stack) |
| Measured results | [`docs/EVALUATION.md`](docs/EVALUATION.md): accuracy on 68 labelled invoices (field-level precision/recall, line items, validation, duplicates), plus end-to-end processing time per document and per page, document success and failure rates, a 1,000-page PDF and cross verification |
| Architecture + DB schema | [`docs/architecture.md`](docs/architecture.md) (Mermaid diagrams) |
| Security | [`docs/SECURITY.md`](docs/SECURITY.md): controls in place, what was tested, what to add before real data |
| AI prompts used | [`docs/PROMPTS.md`](docs/PROMPTS.md) |
| API reference | `http://localhost:8000/docs` (OpenAPI) and the table below |

## The brief, point by point

| Task 1.3 asks for | Where it is | Measured / tested |
|---|---|---|
| Ingest PDFs (text and scanned), images, Excel, CSV | `ingestion/parsers.py`; upload returns a job id, a background worker processes it | 74 of 74 real-format files processed, 0 failures ([benchmark](docs/EVALUATION.md#end-to-end-benchmark-speed-success-and-failure-rates)) |
| PDFs of about 1,000 pages | page-by-page reading with progress, split into one document per invoice (`ingestion/segment.py`) | 1,000-page PDF (500 invoices) split exactly right; all 500 extracted in 42 s; +20 MB memory |
| Extract structured JSON (vendor, number, dates, amounts, line items) | `extraction/`, `GET /api/documents/{id}/json` | header fields ~99% precision and recall, line items 94–98% on 68 labelled invoices ([report](docs/EVALUATION.md)) |
| Validate (totals, required fields, dates, currency) | `validation.py`; errors send the invoice to *Needs review* | validation recall 100% on both sets |
| Detect duplicates | `duplicates.py`: same file, or fuzzy vendor + number + total + date across formats | 6 of 6 duplicates found, 0 false alarms |
| Cross verification: PDF vs PDF, PDF vs Excel/CSV | `crossverify.py`: statements, POs, exports and ledgers; ledger reconciled row by row | 4 of 4 expected outcomes, including the exact fields that differ |
| Search | Postgres full-text + pgvector semantic search, hybrid ranking | `test_api.py`, smoke test |
| Review UI with corrections and history | Next.js app: side-by-side original, editable fields, audit trail | Playwright smoke test in CI |
| Report accuracy, processing time, success and failure rates | `python -m eval.evaluate`, `python -m eval.benchmark` | [`docs/EVALUATION.md`](docs/EVALUATION.md) |
| Performance, scalability, reliability | background jobs (RQ, `--scale worker=N`), pages OCR'd in parallel, streamed uploads, flat memory | median 0.08 s per document, scanned page ~0.2 s |
| Security | upload type and size checks, safe file serving, security headers, rate limit, no secrets in the repo | `test_security.py`, [`docs/SECURITY.md`](docs/SECURITY.md) |
| Tests, CI, Docker | pytest (102 tests), Playwright, GitHub Actions, `docker compose up` | CI green on `main` |

| Documents and checks | Cross verification against a supplier statement and the ledger |
|---|---|
| ![Document list](docs/images/documents.png) | ![Cross verification](docs/images/cross-verification.png) |
| **Ledger reconciliation** | **Reviewing and correcting an invoice** |
| ![Ledger reconciliation](docs/images/ledger-reconciliation.png) | ![Review](docs/images/review.png) |

## Quick start

Requires Docker with Compose v2.

```bash
git clone https://github.com/nahean-rahman/careguide_document_intelligent.git
cd careguide_document_intelligent
docker compose up --build
```

- Web app: http://localhost:3000
- API + interactive docs: http://localhost:8000/docs

The first build downloads the CPU build of PyTorch and bakes the embedding model into the image (a few
minutes); after that the containers run offline. Try the files in [`samples/files/`](samples/files): drag a
few onto the upload area, including `27_classic_badtotal.pdf` (fails validation) and `30_dup_exact_copy.pdf`
(a duplicate).

Services started by compose: `db` (PostgreSQL 16 + pgvector), `redis`, `api` (FastAPI), `worker` (RQ), `web` (Next.js).

### Optional: add an LLM

```bash
cp .env.example .env
# Claude API:
LLM_PROVIDER=anthropic ANTHROPIC_API_KEY=sk-ant-... docker compose up --build
# or a local Ollama server running on the host:
LLM_PROVIDER=ollama OLLAMA_MODEL=llama3.2:3b docker compose up
```

The LLM receives the document text plus the rule-based draft and returns corrected JSON
([prompts](docs/PROMPTS.md)). Its output is merged field by field and is **rejected if it makes the invoice
less internally consistent** than the draft (fewer checks passing). Any provider error falls back to the
rule-based result, so a bad key or a slow model never blocks processing.

## Live demo hosting (free tiers)

The live demo runs the web app on Vercel (`frontend/`) and the API on a free Render web service built from [`backend/Dockerfile.render`](backend/Dockerfile.render), with Render's free
Postgres (pgvector). A free instance has 512 MB of memory, so that image switches three settings:

- `EMBEDDING_BACKEND=onnx`: the same all-MiniLM-L6-v2 model run with onnxruntime instead of torch. The vectors are
  identical (cosine similarity 1.0 against sentence-transformers on the test texts).
- `JOB_MODE=thread`: documents are processed by a background thread inside the API process instead of Redis + RQ;
  documents left queued or half-processed are resumed when the API starts.
- `STORE_FILES_IN_DB=true`: each upload is also stored in Postgres, because the instance's disk is wiped whenever it
  sleeps; missing files are restored on first use.

The browser only talks to the Vercel address: Vercel forwards `/api/*` to Render (`NEXT_PUBLIC_API_URL=same-origin`
and `API_PROXY_TARGET=<render url>` on the Vercel project), so networks that block or slow `onrender.com` still work.

Tested locally capped at 512 MB: all 32 samples processed with a peak of 406 MB. Limits of the free demo: the API sleeps after 15 idle
minutes, the free database expires after 30 days, and anyone with the link can upload or
delete documents (there is no login).

## Hosted demo (one container)

[`deploy/huggingface/`](deploy/huggingface/) packs the whole stack (Postgres + pgvector, Redis, API, worker, web)
into one image that serves on port 7860 and uploads nine sample invoices on start. It runs on any host that runs
one Docker image with about 2 GB of memory, including a Hugging Face Docker Space (which needs a PRO plan as of
December 2026; free accounts can only host static Spaces):

```bash
docker build -f deploy/huggingface/Dockerfile -t careguide-demo .
docker run -p 7860:7860 careguide-demo          # http://localhost:7860
HF_TOKEN=... ./deploy/huggingface/push.sh <hf-user>/<space-name>   # deploy to a Space (PRO plan)
```

The image uses Postgres 17 from Debian; `docker compose` uses Postgres 16. Data in the demo container lives in
`/tmp` and resets on restart. Vercel alone cannot host this app, because the OCR binary, the embedding model and
the background worker do not fit its serverless functions.

## How it works

```
upload ─▶ API stores file, creates Document(status=queued), enqueues RQ job ─▶ returns {document_id, job_id}
worker ─▶ parse (page by page) ─▶ [many invoices in one PDF? split ─▶ one child job per invoice]
       ─▶ extract ─▶ (optional LLM refine) ─▶ validate ─▶ duplicate check ─▶ cross-verify ─▶ embed ─▶ save
         │                                          status: processed | needs_review | split | failed
web    ─▶ polls status ─▶ reviewer opens a document ─▶ corrects fields ─▶ checks re-run, edit recorded
```

1. **Parsing** (`backend/app/ingestion/parsers.py`)
   - Text PDFs: pdfplumber word boxes are re-assembled into lines that keep the page's column layout
     (labels and values stay on one line, table columns stay aligned).
   - Scanned PDFs: any page without a usable text layer is rasterised (pdf2image, 300 DPI) and OCR'd with
     Tesseract (`--psm 4`, inter-word spacing preserved). Mixed PDFs OCR only the pages that need it.
   - Images (JPG/PNG/TIFF/...): EXIF-rotated, greyscaled, upscaled and auto-contrasted, then Tesseract.
   - Excel/CSV: read into a cell grid (openpyxl/pandas; stdlib csv for ragged CSVs).
2. **Extraction** (`backend/app/extraction/`)
   - `heuristics.py`: label-driven rules over the layout text: invoice number/dates/totals with many label
     synonyms, values on the same line, next line, or stacked under the label; vendor from labels or the
     header block (company-suffix and address scoring); line items from the table under a detected header row,
     handling wrapped descriptions, index columns and 1–4 numeric columns; tax lines summed; totals cross-checked.
   - `normalize.py`: money in US and EU formats (`1,234.56`, `1.234,56`), currency from symbols/codes,
     dates in many formats with **document-level day/month disambiguation**.
   - `tabular.py`: spreadsheets in "form" layout (label cell → value right or below, plus an item table) and
     "export" layout (one row per line item with invoice columns repeated).
   - `llm.py`: the provider interface (`none` / `ollama` / `anthropic`).
   - Each field gets a confidence score shown in the review UI.
3. **Validation** (`backend/app/validation.py`): required fields; quantity × unit price = amount per line;
   line items sum to the subtotal; subtotal + tax = total (or lines + tax when there is no subtotal);
   negative amounts; unusual tax rate; invoice date not in the future or implausibly old; due date not before
   the invoice date; ISO 4217 currency. Errors put the document in **Needs review**.
4. **Duplicates** (`backend/app/duplicates.py`): identical SHA-256, or a weighted fuzzy match on vendor
   (token-set similarity, legal suffixes ignored) + normalised invoice number + total + date. Same number, total
   and date counts as a duplicate even if OCR garbled the vendor name. Catches exact re-sends, re-scans and the
   same invoice re-sent in another format.
5. **Search** (`backend/app/search.py`): keyword search with Postgres full-text search (`websearch_to_tsquery`,
   GIN index, `ts_headline` snippets) plus exact invoice-number/vendor matches; semantic search with
   `all-MiniLM-L6-v2` embeddings in pgvector (HNSW, cosine); hybrid = reciprocal-rank fusion (default).
6. **Cross verification** (`backend/app/crossverify.py`): upload purchase orders, supplier statements,
   accounting exports or ledgers as *reference records* (`role=reference`). Invoices pair with them by
   normalised invoice number when the vendor agrees, and vendor, dates, currency, subtotal, tax, total and
   each line item (paired by description) are compared. Differences in money put the invoice in Needs review.
   A ledger sheet is reconciled row by row: matched, wrong amount, no invoice uploaded, invoice not in the
   ledger. Uploading, correcting or deleting either side re-runs the affected checks.
7. **Long PDFs** (`backend/app/ingestion/segment.py`, `parsers.py`): pages are read one at a time with
   progress saved; a PDF holding several invoices is split wherever the invoice number changes (pages without
   one stay with the invoice before them) and each invoice becomes its own document and job. Uploads stream to
   disk with the size limit (`MAX_UPLOAD_MB`, default 300) checked as bytes arrive.
8. **Review** (`frontend/`): document list with live status and filters, side-by-side original/extracted-text
   view, editable fields and line items with confidence markers, inline validation results, duplicate banner,
   approve/save, and per-field correction history (who, when, old → new, note).

## API

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/documents` | Upload one or more files (`multipart/form-data`, field `files`; optional `role=invoice\|reference`). Returns `[{document_id, job_id, filename, status}]` with **202**. |
| `GET` | `/api/jobs/{job_id}` | Job status (document status + RQ status/error). |
| `GET` | `/api/documents?status=` | List documents with summary fields. |
| `GET` | `/api/documents/{id}` | Full document: metadata, extracted invoice, line items, confidence, validation issues, duplicate info, raw text. |
| `GET` | `/api/documents/{id}/json` | The structured invoice JSON (extraction output contract). |
| `PATCH` | `/api/documents/{id}/invoice` | Save corrections `{fields: {...}, line_items: [...], corrected_by, note}`; re-runs validation, duplicate check and indexing. Empty body = approve. `{"not_duplicate": true}` = the reviewer confirms it is not a duplicate. |
| `GET` | `/api/documents/{id}/history` | Correction history. |
| `GET` | `/api/documents/{id}/reconciliation` | For a ledger: per-row result (matched / mismatch / missing) and invoices not in the ledger. |
| `GET` | `/api/compare?a=&b=` | Compare any two extracted documents field by field and line by line. |
| `POST` | `/api/documents/{id}/reprocess` | Re-run extraction. |
| `GET` | `/api/documents/{id}/file` · `/preview?page=` | Original file · PNG page preview. |
| `DELETE` | `/api/documents/{id}` | Delete a document and its file. |
| `GET` | `/api/search?q=&mode=keyword\|semantic\|hybrid` | Search. |
| `GET` | `/api/stats` · `/api/health` | Counts by status · health. |

Example output of `GET /api/documents/{id}/json`:

```json
{
  "vendor_name": "Apex Diagnostics Inc", "invoice_number": "63242",
  "invoice_date": "2025-05-12", "due_date": "2025-05-26", "currency": "BDT",
  "subtotal": "331.08", "tax": "49.66", "total": "480.74", "bill_to": "Mrs. Ayesha Rahman",
  "line_items": [
    {"description": "Mobility assessment", "quantity": "2", "unit_price": "137.36", "amount": "274.72"},
    {"description": "Wound dressing kit", "quantity": "4", "unit_price": "14.09", "amount": "56.36"}
  ],
  "confidence": {"invoice_number": 0.9, "total": 0.85, "...": "..."},
  "method": "heuristic",
  "validation": {"is_valid": false, "issues": [{"code": "total_mismatch", "severity": "error", "field": "total",
    "message": "subtotal 331.08 + tax 49.66 = 380.74, but total is 480.74."}]},
  "duplicate_of": null,
  "source": {"document_id": "…", "filename": "27_classic_badtotal.pdf", "parse_method": "pdf-text"}
}
```

## Development without Docker

Needs Python 3.11, PostgreSQL 16 with pgvector, Redis, Tesseract and Poppler (`apt install tesseract-ocr poppler-utils`).

```bash
cd backend
python3.11 -m venv .venv && . .venv/bin/activate
pip install torch==2.5.1 --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements-dev.txt
export DATABASE_URL=postgresql+psycopg://careguide:careguide@localhost:5432/careguide
uvicorn app.main:app --reload            # API (creates tables + pgvector extension on start)
python -m app.worker                     # worker, in another terminal
# no Redis? JOB_MODE=sync processes uploads inline in the API process

cd ../frontend && npm ci && npm run dev  # http://localhost:3000
```

## Tests and evaluation

```bash
cd backend
python -m pytest -q                       # 102 tests: parsing (all formats incl. OCR), extraction, normalisation,
                                          # validation, duplicates, cross verification, bundle splitting, parallel OCR, security, LLM merge/fallback, API (needs a Postgres test DB:
                                          # DATABASE_URL=...careguide_test)
python -m eval.generate_samples           # regenerate samples/ (seeded, deterministic)
python -m eval.generate_crosscheck        # regenerate samples/crosscheck/ (references, ledger, bundle)
python -m eval.benchmark                  # end-to-end runs through the API: speed, success/failure rates,
                                          # 1,000-page PDF, cross verification -> docs/benchmark.md
python -m eval.evaluate                   # writes docs/EVALUATION.md (includes benchmark.md) + evaluation_results.json

cd ../frontend
npm run e2e                               # Playwright smoke test against a running stack
npm run walkthrough                       # re-record demo/walkthrough.webm
```

GitHub Actions ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs the pytest suite, the evaluation
(failing on accuracy regressions), the Playwright smoke test against a live API + worker + web, and a clean
`docker compose up --build` that uploads a scanned invoice and waits for the worker to process it.

## Results (summary)

Measured by `python -m eval.evaluate` on 68 labelled synthetic invoices, no LLM
([full report with every error](docs/EVALUATION.md)):

| Set | Header fields P / R | Line items P / R | Validation P / R | Duplicates P / R |
|---|---|---|---|---|
| Development (32 docs, rules tuned on these) | 99.7% / 99.3% | 98.5% / 98.5% | 100% / 100% | 100% / 100% |
| Held-out, **first run** (36 docs, new template + seed) | 100.0% / 98.1% | 97.8% / 94.4% | 50% / 100% | 100% / 100% |
| Held-out, after one general fix | 100.0% / 99.1% | 97.8% / 94.4% | 60% / 100% | 100% / 100% |

End to end through the API, job pipeline and database (`python -m eval.benchmark`, 4 vCPU, one job at a time):

| Measure | Result |
|---|---|
| Document success rate / failure rate (74 real-format files) | **100% / 0%** (14 routed to Needs review, 12 of them the set's deliberately broken invoices and duplicates) |
| Unreadable files (corrupt, blank, empty, unsupported) | 7 of 7 handled cleanly: refused at upload or marked Failed / Needs review with the reason |
| Processing time per document | median 0.08 s, p95 1.9 s (text PDF 0.08 s, scanned PDF 1.8 s, photo 0.8 s, Excel/CSV ~0.06 s) |
| 1,000-page PDF (500 invoices) | read + split in **~7 s (~150 pages/s)**, all 500 invoices extracted in ~42 s end to end; split exactly right; +20 MB memory |
| Scanned pages | ~0.2 s per page in a long scanned PDF (4 pages OCR'd at once, `OCR_WORKERS`) |
| Cross verification (statement PDF, CSV export, Excel ledger) | 4 of 4 expected outcomes, including the exact fields that differ |

Remaining extraction errors are OCR misreads on noisy scans (e.g. a quantity "1" read as "BE"), which validation then flags for
review. The dataset is synthetic; real invoices will score lower. See Limitations in the report.

## Repository layout

```
backend/
  app/ ingestion/ extraction/ api/   FastAPI app, parsers, extractors, routes
       validation.py duplicates.py search.py embeddings.py pipeline.py jobs.py worker.py models.py
       crossverify.py ingestion/segment.py
  eval/ generate_samples.py generate_crosscheck.py evaluate.py benchmark.py
  tests/
frontend/  Next.js 14 app (app/, components/, lib/), Playwright e2e/
samples/           development set: 32 files + ground_truth/*.json + manifest.json
samples_holdout/   held-out set: 36 files
samples/crosscheck/ invoices + references (statements, CSV export, ledger) + an 8-invoice bundle PDF
docs/  architecture.md  EVALUATION.md  PROMPTS.md
demo/walkthrough.webm
docker-compose.yml  .env.example
```

## Design decisions and trade-offs

- **Rules first, LLM optional.** The brief required no paid keys. Layout-aware rules are fast (well under a
  second per text PDF), deterministic, explainable and testable; their weak spot is layouts unlike anything
  seen, which is exactly where the optional LLM pass helps. The quality guard keeps the LLM from overriding an
  invoice whose numbers already reconcile.
- **Arithmetic as a self-check.** Because totals must reconcile, the validation rules double as an extraction
  confidence signal; documents that don't reconcile go to a human instead of silently into the ledger.
- **Postgres for everything searchable.** One database for records, full-text and vectors keeps operations
  simple and makes hybrid search a single round-trip per mode.
- **RQ `SimpleWorker`.** Jobs run in the worker process (no fork per job) so the embedding model is loaded
  once; torch also deadlocks in forked children. Scale out by running more worker containers
  (`docker compose up --scale worker=3`). A restarted worker re-queues documents left in `processing`.
- **Corrections are first-class.** Every field change is stored with old/new values, reviewer and note; a
  corrected invoice is re-validated, re-checked for duplicates and re-indexed so search reflects the fix.

## Limitations / next steps

- Evaluation data is synthetic (see the report). Next step: label a sample of real invoices.
- A 1,000-page scanned PDF takes about 4 minutes to read on 4 vCPU (pages are OCR'd 4 at a time within one
  job); spreading one file's pages over several machines would need page-range jobs.
- Splitting long PDFs relies on an invoice number at the top of each invoice's first page; a batch of
  invoices without numbers stays one document.
- Cross verification pairs records by invoice number; a purchase order that carries only a PO number (no
  invoice number) is not paired yet. Matching on PO number is a small extension of `invoice_key`.
- No authentication; the reviewer name is free text. Add single sign-on and roles before real use (see
  [`docs/SECURITY.md`](docs/SECURITY.md)).
- Corrections could be fed back as few-shot examples for the LLM pass, or to learn vendor-specific templates.
