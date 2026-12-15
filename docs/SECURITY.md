# Security

What protects the system today, what was tested, and what to add before real (patient or payment) data goes
in. Invoices carry personal and financial data, so the defaults lean towards refusing input over guessing.

## Controls in place

| Area | Control | Where | Tested by |
|---|---|---|---|
| Secrets | None in the repository or its history; every setting comes from the environment (`.env.example` holds placeholders only). The optional LLM key (`ANTHROPIC_API_KEY`) is read from the environment and never logged or returned. | `backend/app/config.py` | history scanned before publishing |
| No data leaves the system | Extraction, OCR and embeddings run locally; nothing is sent to a third-party AI service unless `LLM_PROVIDER` is set on purpose. | `extraction/llm.py`, `embeddings.py` | default config in CI |
| Upload type | Only PDF, images, Excel and CSV are accepted, by content (`%PDF`, ZIP signature) as well as name; anything else is refused with 415 before it is stored. | `ingestion/parsers.py: detect_file_type` | `test_api.py`, smoke test |
| Upload size | Size is enforced while the upload streams to disk (`MAX_UPLOAD_MB`), so an oversized file is cut off at the limit instead of being read into memory first. Empty files are refused. | `api/routes.py: _receive` | `test_api.py`, live 60 MB check |
| Atomic batches | If one file of a batch is refused, none of the batch is stored. | `api/routes.py: upload_documents` | `test_api.py` |
| File names | Only the base name is kept (path parts and slashes removed) and each file is stored as `<server-generated UUID>_<name>` inside the storage folder, so an upload cannot choose where it is written. | `api/routes.py` | code review |
| Serving uploads back | The type of a downloaded original comes from what the file was detected as (PDF, a known image type), never from the `Content-Type` the uploader sent; spreadsheets and anything unknown download as attachments; `X-Content-Type-Options: nosniff` on every response. This stops an HTML file uploaded as `invoice.pdf` from running as a page on the app's own origin. | `api/routes.py: served_type`, `main.py` | `test_security.py` |
| Browser hardening | `X-Frame-Options: DENY` (no clickjacking), `Referrer-Policy`, `Permissions-Policy`, no `X-Powered-By`, on both the API and the web app. React escapes all extracted text; the only HTML rendered is search highlighting, which escapes everything except the `<mark>` tags the database adds. | `main.py`, `frontend/next.config.mjs`, `app/search/page.tsx` | `test_security.py` |
| Abuse of a shared deployment | Per-client limit on upload requests (`UPLOAD_RATE_PER_MINUTE`, HTTP 429 with `Retry-After`). | `api/routes.py: upload_rate_limit` | `test_security.py` |
| Injection | All SQL goes through SQLAlchemy with bound parameters (search uses `websearch_to_tsquery` on a parameter); OCR and PDF tools run as argument lists, never through a shell. | `search.py`, `ingestion/parsers.py` | code review |
| Hostile files | Corrupt, truncated or fake files fail inside the job with a readable reason and never take the API down; one bad file in a batch of many does not affect the others. | `pipeline.py` | `eval/benchmark.py` failure set (7 files) |
| Auditability | Every correction stores the old and new value, who made it, when, and an optional note; re-running extraction keeps the history. | `corrections` table | `test_api.py` |
| CORS | The API only answers browsers from the configured origins (`CORS_ORIGINS`). The live demo's browser traffic goes only to the web app's own address. | `main.py` | live check |

## What the public demo deliberately leaves open

The live demo has **no login**, so reviewers can try it without an account. Anyone with the link can view, upload,
correct and delete documents. It holds synthetic invoices only. Do not upload real data to it.

## Before production use

1. **Authentication and roles**: put the app behind the organisation's single sign-on (OIDC) and record the
   signed-in user as the reviewer instead of the free-text name. Separate roles for uploading, reviewing and
   approving.
2. **Encryption at rest** for stored files and the database (managed Postgres with encryption, encrypted volume
   or object storage with server-side encryption), TLS everywhere (already the case on the hosted demo).
3. **Retention**: delete originals after an agreed period, keep only the extracted record and its history.
4. **Malware scanning** of uploads (e.g. ClamAV) before parsing, and parsing in a sandboxed worker with no
   network access.
5. **Dependency scanning** in CI (`pip-audit`, `npm audit`) and pinned base images.
6. **If an LLM provider is enabled**: a data-processing agreement with the provider, or a local model (Ollama),
   since invoice text would leave the system.
