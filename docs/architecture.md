# Architecture

## Components

```mermaid
flowchart LR
    user([Reviewer]) -->|upload, review, correct, search| web

    subgraph Browser
      web[Next.js 14 + Tailwind<br/>Documents · Review · Search]
    end

    web -->|REST / JSON| api

    subgraph Backend
      api[FastAPI<br/>app/api/routes.py]
      worker[RQ SimpleWorker<br/>app/worker.py]
      subgraph Pipeline [app/pipeline.py]
        direction TB
        parse[Parse<br/>pdfplumber · pdf2image+Tesseract · pandas/openpyxl/csv]
        extract[Extract<br/>layout rules · spreadsheet rules]
        llm[(Optional LLM refine<br/>none · Ollama · Claude)]
        validate[Validate<br/>arithmetic · required · dates · currency]
        dedupe[Duplicate check<br/>SHA-256 + fuzzy vendor/number/total/date]
        embed[Embed<br/>all-MiniLM-L6-v2, local]
        parse --> extract --> llm --> validate --> dedupe --> embed
      end
      worker --> Pipeline
    end

    api -->|enqueue job id| redis[(Redis<br/>RQ queue)]
    redis --> worker
    api <-->|SQLAlchemy| pg[(PostgreSQL 16 + pgvector<br/>records · tsvector GIN · HNSW vectors)]
    Pipeline -->|save invoice, issues, embedding| pg
    api <--> files[(Upload volume<br/>original files, previews)]
    worker <--> files
```

## Request flow

```mermaid
sequenceDiagram
    autonumber
    participant W as Web
    participant A as API
    participant R as Redis (RQ)
    participant K as Worker
    participant D as Postgres

    W->>A: POST /api/documents (files)
    A->>A: detect type, SHA-256, store file
    A->>D: INSERT documents (status=queued)
    A->>R: enqueue process_document(id)
    A-->>W: 202 [{document_id, job_id}]
    loop every 1.5 s while queued/processing
        W->>A: GET /api/documents
    end
    R->>K: job
    K->>D: status=processing
    K->>K: parse page by page (progress saved) → split multi-invoice PDFs into child documents (each enqueued)
    K->>K: extract → (LLM) → validate → duplicates → cross-verify vs reference records → embed
    K->>D: INSERT invoices, line_items; status=processed | needs_review | failed
    W->>A: GET /api/documents/{id}
    W->>A: PATCH /api/documents/{id}/invoice (corrections)
    A->>D: INSERT corrections (old → new); re-validate, re-check duplicates, re-embed
    A-->>W: updated document (status=reviewed | needs_review)
    W->>A: GET /api/search?q=…&mode=hybrid
    A->>D: full-text (ts_rank_cd) + vector (cosine) → RRF fusion
```

## Document status lifecycle

```mermaid
stateDiagram-v2
    [*] --> queued: upload
    queued --> processing: worker picks job
    processing --> processed: all checks pass
    processing --> needs_review: validation error or possible duplicate
    processing --> failed: unreadable / unsupported content
    processing --> split: PDF holds several invoices (children are queued)
    processed --> reviewed: reviewer approves or corrects
    needs_review --> reviewed: corrections make all checks pass
    needs_review --> needs_review: corrections saved, errors remain
    failed --> queued: reprocess
    processed --> queued: reprocess
    needs_review --> queued: reprocess
```

## Database schema

Tables are created by `app/db.py:init_db()` from the SQLAlchemy models in `app/models.py` (plus the
`vector` extension and the GIN/HNSW indexes).

```mermaid
erDiagram
    documents ||--o| invoices : "has extraction"
    invoices ||--o{ line_items : contains
    invoices ||--o{ corrections : "audit trail"
    documents ||--o{ invoices : "duplicate_of"
    documents ||--o{ document_file_parts : "copy of upload in 1 MB pieces (STORE_FILES_IN_DB)"
    documents ||--o{ documents : "parent_id: bundle parts"
    documents ||--o{ ledger_entries : "rows of a ledger"

    documents {
        uuid id PK
        varchar filename
        varchar content_type
        varchar file_type "pdf | image | xlsx | csv"
        varchar sha256 "indexed; exact-duplicate check"
        int size_bytes
        varchar storage_path
        varchar status "queued | processing | processed | needs_review | reviewed | split | failed (indexed)"
        varchar role "invoice | reference (records to check invoices against)"
        varchar kind "invoice | ledger | bundle"
        uuid parent_id FK "bundle this part came from (indexed, ON DELETE CASCADE)"
        int page_start "pages of the bundle, 1-based"
        int page_end
        int pages_done "progress while parsing"
        int processing_ms "time the last job took"
        varchar job_id "RQ job id (indexed)"
        text error
        varchar parse_method "pdf-text | ocr | pdf-mixed | table"
        int page_count
        text raw_text
        timestamptz created_at
        timestamptz updated_at
        timestamptz processed_at
    }
    invoices {
        uuid id PK
        uuid document_id FK "unique"
        varchar vendor_name "indexed"
        varchar invoice_number "indexed"
        date invoice_date
        date due_date
        varchar currency "ISO 4217"
        numeric subtotal "14,2"
        numeric tax "14,2"
        numeric total "14,2"
        text bill_to
        jsonb confidence "per-field 0..1"
        varchar extraction_method "heuristic | heuristic-ocr | table-form | table-export | +anthropic/+ollama"
        jsonb validation_issues "[{code, severity, field, message}]"
        bool is_valid
        uuid duplicate_of_id FK "documents.id"
        float duplicate_score
        varchar duplicate_reason
        uuid duplicate_dismissed_of "reviewer: not a duplicate of this document"
        varchar invoice_key "invoice number normalised for pairing (indexed)"
        jsonb cross_checks "[{source_kind, source_document_id, status, fields[], line_items}]"
        text search_text
        tsvector search_tsv "GENERATED from search_text; GIN index"
        vector embedding "384-d; HNSW cosine index"
        bool reviewed
        timestamptz updated_at
    }
    line_items {
        int id PK
        uuid invoice_id FK
        int position
        text description
        numeric quantity "14,3"
        numeric unit_price "14,2"
        numeric amount "14,2"
    }
    corrections {
        int id PK
        uuid invoice_id FK
        varchar field "a header field, line_items, approved, reprocessed or duplicate_dismissed"
        jsonb old_value
        jsonb new_value
        varchar corrected_by
        text note
        timestamptz created_at
    }
    ledger_entries {
        int id PK
        uuid document_id FK "the ledger document"
        int row "sheet row"
        varchar invoice_number
        varchar invoice_key "indexed"
        varchar vendor_name
        date invoice_date
        date due_date
        varchar currency
        numeric subtotal
        numeric tax
        numeric total
    }
    document_file_parts {
        uuid document_id PK "FK documents.id, ON DELETE CASCADE"
        int part PK "0, 1, 2, ..."
        bytea data "at most 1 MB"
    }
```

DDL beyond the table definitions:

```sql
CREATE EXTENSION IF NOT EXISTS vector;
-- invoices.search_tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', coalesce(search_text, ''))) STORED
CREATE INDEX ix_invoices_search_tsv ON invoices USING gin (search_tsv);
CREATE INDEX ix_invoices_embedding  ON invoices USING hnsw (embedding vector_cosine_ops);
```

## Module map

| Module | Responsibility |
|---|---|
| `app/ingestion/parsers.py` | File type detection; PDF layout text; OCR for scanned pages and images; spreadsheet grids |
| `app/extraction/heuristics.py` | Rule-based extraction from layout/OCR text |
| `app/extraction/tabular.py` | Rule-based extraction from spreadsheet grids |
| `app/extraction/normalize.py` | Money, date (with day/month disambiguation), currency, invoice-number normalisation |
| `app/extraction/llm.py`, `prompts.py` | Pluggable LLM provider interface, prompts, merge + quality guard |
| `app/extraction/extractor.py` | Chooses the extractor, applies the optional LLM pass |
| `app/validation.py` | Business rules → list of issues (error/warning) |
| `app/duplicates.py` | Exact + fuzzy duplicate scoring |
| `app/embeddings.py` | Local sentence-transformers embedder (or hashing embedder for tests) |
| `app/search.py` | Keyword, semantic and hybrid (RRF) search |
| `app/pipeline.py` | The job: parse → extract → validate → dedupe → embed → persist |
| `app/jobs.py`, `app/worker.py` | RQ enqueue/status; worker entry point (re-queues orphaned jobs on start) |
| `app/api/routes.py` | REST API |

## Cross verification

`app/crossverify.py` holds the comparison logic; `app/pipeline.py` decides what to compare.

- Every invoice gets an `invoice_key`: its number upper-cased with everything but letters and digits removed
  (`INV-2024/0042` and `inv 2024 0042` pair up). Two records are counterparts when their keys are equal and the
  vendors are not clearly different (token-set similarity ≥ 85 after removing legal suffixes).
- An invoice (`role=invoice`) is compared with every reference document (`role=reference`) and ledger row that
  is its counterpart: vendor, dates, currency, subtotal, tax and total, then line items paired by description
  similarity and compared on quantity, unit price and amount. The result is stored in `invoices.cross_checks`;
  a money difference adds a `cross_check_mismatch` error (→ needs review), other differences a warning.
- A reference spreadsheet with an invoice-number column and an amount column, and at least two different
  invoice numbers, is a **ledger** (`kind=ledger`): its rows go to `ledger_entries`, and
  `GET /api/documents/{id}/reconciliation` returns matched / mismatch / missing rows and invoices not in it.
- Checks are symmetric in time: uploading, correcting or deleting either side re-runs the checks of the
  invoices that share its key (`recheck_invoices`).

## Long PDFs

- `parse_pdf` opens pages one at a time, takes the text (OCR only for pages without a text layer), closes the
  page and saves progress every 10 pages, so memory does not grow with page count.
- `ingestion/segment.py` finds the invoice number at the top of each page; a new number starts a new invoice
  and pages without one stay with the previous invoice. If the file holds more than one invoice, the document
  becomes a `bundle` (`status=split`) and one child document per invoice is created, sharing the stored file,
  with its page range and pre-extracted text, and queued as its own job, so several workers can process a
  large file in parallel.
- Uploads are streamed to disk in 1 MB chunks while hashing, with the size limit (`MAX_UPLOAD_MB`, 300 by
  default) enforced as the bytes arrive.
