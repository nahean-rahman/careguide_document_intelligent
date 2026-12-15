# AI prompts used

Two kinds of prompts are part of this project:

1. **Runtime prompts**: what the system sends to an LLM when the optional refinement pass is enabled
   (`LLM_PROVIDER=anthropic` or `ollama`). They live in
   [`backend/app/extraction/prompts.py`](../backend/app/extraction/prompts.py) and are reproduced below.
2. **Development prompts**: the prompts given to the AI coding assistant (Claude Code) that built the
   project, listed in order with what each led to.

## 1. Runtime extraction prompts

The default configuration (`LLM_PROVIDER=none`) sends **no** prompts: extraction is rule-based. When a provider
is configured, the pipeline calls it once per document with the system prompt and the user template filled with
the rule-based draft (as JSON) and the document text (first 12,000 characters). Temperature is 0 for Ollama
(`format: "json"`); the Claude call uses the Messages API with `max_tokens: 2048`.

### System prompt

```text
You are an invoice data extraction engine. You read the raw text of one invoice (produced by PDF text extraction, OCR or a spreadsheet dump, so spacing and line breaks may be noisy) and return ONLY a JSON object, with no prose and no markdown fences.

Rules:
- Copy values exactly as printed; never invent or compute a value that is not in the text. Use null when a field is absent.
- Dates: ISO 8601 (YYYY-MM-DD). Resolve ambiguous numeric dates using other dates in the document and the currency/locale.
- Money: plain decimal numbers as strings with a dot as the decimal separator, no symbols or thousands separators ("1234.50").
- currency: ISO 4217 code (USD, EUR, GBP, BDT, INR, ...), inferred from symbols or codes in the text.
- vendor_name: the business issuing the invoice (the seller), not the customer in the "Bill to" block.
- tax: the total tax amount (sum of all tax lines), not a rate.
- line_items: one object per billed line, in order; exclude subtotal, tax, discount-summary and total rows.
```

### User prompt template

`{draft}` is the rule-based extraction as JSON, `{text}` the parsed document text.

```text
Extract the invoice fields from the text below.

Return JSON with exactly these keys:
{{"vendor_name": string|null, "invoice_number": string|null, "invoice_date": "YYYY-MM-DD"|null,
  "due_date": "YYYY-MM-DD"|null, "currency": string|null, "bill_to": string|null,
  "subtotal": string|null, "tax": string|null, "total": string|null,
  "line_items": [{{"description": string, "quantity": string|null, "unit_price": string|null, "amount": string|null}}]}}

A rule-based extractor already produced this draft; correct it where the text disagrees and fill its nulls:
{draft}

Invoice text:
<<<
{text}
>>>
```

### Why this shape

- **Draft-and-correct, not extract-from-scratch.** Giving the model the rule-based draft makes it a verifier: it
  only has to fix what the rules got wrong or missed. That shortens outputs and anchors values that the rules
  already reconciled.
- **"Copy values exactly; never compute."** Invoices with wrong arithmetic must stay wrong in the extracted data
  so that validation can flag them. A model that "helpfully" fixes the total would hide the error.
- **Strict output contract.** Fixed keys, ISO dates and dot-decimal strings make the response machine-checkable;
  `parse_json_object` tolerates code fences and stray prose.
- **Guard rails in code, not just in the prompt.** `refine_with_llm` merges the response field by field, keeps
  draft values the model omitted, and **discards the whole response if the merged invoice passes fewer
  consistency checks than the draft** (line items vs subtotal, subtotal + tax vs total). Provider errors fall back
  to the draft. Tests in `backend/tests/test_llm.py` cover each case with a fake provider.

## 2. Development prompts (AI coding assistant)

The project was built with Claude Code. The main prompt, verbatim:

```text
Build Care Guide's AI Engineer assessment (Task 1.3, AI-Powered Document Intelligence System) end to end in this
repo (careguide-document-intelligence, public), push to main, and report the repo link. Deadline: Wed Dec 16,
8 PM Dhaka. Don't wait on me for decisions; use these. Write all code yourself; don't copy other candidates'
public repos.

Requirements (from the task): ingest PDFs (including scanned), images, Excel and CSV; extract invoice fields to
structured JSON; validate totals; detect duplicates; REST APIs; background jobs; keyword search and semantic
search; React/Next.js frontend for upload, review and corrections; README, architecture diagram, database
schema, tests, measured accuracy/evaluation report, recorded walkthrough, and the AI prompts used.

Decisions:
- No paid API keys. The app must work fully with free, local components: layout-aware parsing + regex/heuristics
  (and a small local open model via Ollama only if it runs here), behind a pluggable LLM provider interface so a
  Claude API key can be added later by env var. Say so in the README.
- Backend: Python 3.11, FastAPI, SQLAlchemy, PostgreSQL 16 + pgvector. Background jobs: Redis + RQ worker;
  upload returns a job id.
- OCR/parsing: pdfplumber for text PDFs, pdf2image + Tesseract for scanned PDFs and images, pandas/openpyxl for
  Excel/CSV.
- Search: Postgres full-text + pgvector embeddings (sentence-transformers all-MiniLM-L6-v2, local).
- Validation: line items sum to subtotal, subtotal + tax = total, required fields, date/currency sanity.
  Duplicates: file hash plus fuzzy match on vendor + invoice number + total + date.
- Frontend: Next.js 14 + Tailwind: upload, document list with status, review/correct screen (edits saved with
  history), search page.
- docker compose up runs db, redis, api, worker, web from a clean clone.
- Tests: pytest for extraction, validation, duplicates and API; Playwright smoke test; GitHub Actions CI green.
- Evaluation: create 25+ sample invoices (generated PDFs, scanned-style images, xlsx, csv) with ground-truth
  JSON; script measures field-level accuracy, precision and recall and writes docs/EVALUATION.md with real
  numbers.
- Docs: README (setup, architecture, API), docs/architecture.md with a Mermaid diagram, DB schema,
  docs/PROMPTS.md with the AI prompts used.
- Walkthrough: Playwright records a demo of the full flow to demo/walkthrough.webm, committed.
- No secrets, API keys or personal data in the repo.

Done means: repo public, CI green, clean-clone run works, evaluation numbers real, demo video committed. Then
reply with the repo link and a 3-line summary.
```

Follow-up prompt during the build: *"do whatever is recommended … do it completely autonomous and complete it."*

How the assistant worked from that prompt (summarised from the session):

| Step | What was asked / decided | Result |
|---|---|---|
| Environment | Use only free local components; check Ollama | Ollama's model registry was not reachable from the build sandbox, so the Ollama provider is implemented and unit-tested with a fake, but not exercised live. Tesseract, pgvector and the MiniLM model were installed locally. |
| Data first | Generate a labelled dataset before tuning rules | `eval/generate_samples.py`: 5 PDF layouts × text/scanned/photo, Excel + CSV layouts, deliberate total errors, 3 kinds of duplicates. |
| Measure, then fix | Run the evaluator, read every error, fix root causes | First dev-set run: 88.5% precision / 85.8% recall. Root causes fixed: pdfplumber's layout mode split names into columns (re-built lines from word boxes), day/month ambiguity (document-level vote), EU number format, "TAX INVOICE" read as a tax line, bill-to in a second column, spreadsheet header underscores. |
| Honest held-out | Write a new template after tuning; report its first run | See `docs/EVALUATION.md`, "How the held-out numbers moved". |
| Infra bugs found by running it | Real RQ worker + real model | torch deadlocks in RQ's forked work-horse → `SimpleWorker`; orphaned `processing` jobs → re-queued on worker start; PDFs don't render in headless Chromium iframes → server-side PNG previews. |
