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
    K->>K: parse → extract → (LLM) → validate → duplicates → embed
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
    documents ||--o| document_files : "copy of upload (STORE_FILES_IN_DB)"

    documents {
        uuid id PK
        varchar filename
        varchar content_type
        varchar file_type "pdf | image | xlsx | csv"
        varchar sha256 "indexed; exact-duplicate check"
        int size_bytes
        varchar storage_path
        varchar status "queued | processing | processed | needs_review | reviewed | failed (indexed)"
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
    document_files {
        uuid document_id PK "FK documents.id, ON DELETE CASCADE"
        bytea data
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
