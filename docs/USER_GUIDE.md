# User guide

**Live demo:** https://careguide-document-intelligence.vercel.app

## What it is for

The system reads incoming invoices for you. You upload an invoice as a PDF, a scan, a photo, an Excel sheet or a
CSV. The system pulls out the vendor, invoice number, dates, amounts and line items, and checks that the numbers
add up. It warns you if the same invoice has already been uploaded, and makes every invoice searchable. A
person then reviews what was extracted, fixes anything that is wrong and approves it. Every change is recorded.

It also **cross-verifies** invoices against the records you already hold: a purchase order or supplier
statement (PDF), an accounting export (CSV/Excel) or your payables ledger (Excel). Totals, tax, dates and line
items that disagree are flagged, and a ledger is reconciled row by row (missing invoices, wrong amounts,
invoices not booked). Long PDFs holding many invoices (up to about 1,000 pages) are split into one invoice each.

## Using it, step by step

### 1. Upload invoices
On the **Documents** page, drop files onto the upload box or click **choose files**. You can upload several
files at once.

- Accepted formats: PDF (text or scanned), PNG, JPG, TIFF, BMP, WebP, Excel (.xlsx, .xls), CSV and TSV.
- One PDF may hold many invoices (a month's batch, up to about 1,000 pages). It is read page by page, the list
  shows progress ("page 340 of 1000"), and it is split into one document per invoice (see step 6).
- Maximum size: 300 MB per file when you run it yourself; the free live demo accepts up to 50 MB.
- The toggle above the upload box says what you are uploading: **Invoices** (the default) or **Reference
  records**, the documents to check invoices against (see step 6).
- The upload is rejected if any file in it is unsupported, and nothing is stored. You see which file was the problem.

### 2. Watch them being processed
Each file appears in the list straight away as **Queued**, then **Processing**. The list refreshes by itself.
A typed PDF takes about a second; a scan or photo takes a few seconds, because the system reads the text from
the image (OCR). Each document ends in one of these states:

| Status | Meaning | What to do |
|---|---|---|
| **Processed** | Extracted and every check passed | Optional: open it and approve it |
| **Needs review** | A check failed, or it may be a duplicate | Open it and fix or decide |
| **Reviewed** | A person has checked and approved it | Nothing |
| **Split into invoices** | A PDF holding several invoices; each one is now its own document | Open it to see the parts |
| **Failed** | The file could not be read (corrupt, password-protected, or not what its name says) | Upload a better copy |

Use the filter buttons above the list (All, Needs review, Processed, Reviewed, In progress, Failed,
Cross-check mismatch, Reference records) to work through a queue. Tags under a file name say what it is:
**Reference**, **Ledger**, **Bundle · 8 invoices**, or **pp. 3–4 of a bundle** for one invoice taken from a long PDF.

### 3. Review an invoice
Click a file name. The original document is on the left; you can switch to **Extracted text** to see what the
system read. The extracted fields are on the right.

- Each field has a confidence mark: **High** (reliable), **Check** (worth a look) or **Low** (please check).
- The **Checks** box at the top lists problems. Red items block approval; amber items are warnings. If all is
  well, you see a green "All checks passed" message.
- The checks are: subtotal + tax = total; line items add up to the subtotal; each line's quantity × price =
  amount; vendor, invoice number, date and total are present; the invoice date is not in the future and the due
  date is not before it; amounts are not negative; the currency is a known ISO code.

### 4. Correct and approve
- Edit any field, or add, change or remove line items. Enter your name in **Reviewer**, and a note if you
  like, then click **Save corrections**. The checks run again at once.
- If everything is already right, click **Approve as correct**. The button is hidden while a red issue is
  open, so an invoice whose numbers don't add up cannot be approved by mistake.
- **Correction history** at the bottom shows every change: who made it, when, and the old and new value.
- **Re-run extraction** reads the file again from scratch. Your history is kept, but corrected fields are
  replaced by the new extraction.
- **Delete document** removes the invoice and its file.

### 5. Duplicates
When an invoice matches one uploaded earlier, an amber **Possible duplicate** banner appears, with a link to
the earlier document and the reason. A match is either an identical file, or the same vendor, invoice number,
total and date, even when one copy is a PDF and the other a scan or a CSV row. The earlier upload counts as
the original; only later copies are flagged.

- If it really is a duplicate, don't pay it twice. Delete it, or leave it in **Needs review**.
- If it is a separate invoice that only looks similar, click **mark it as not a duplicate** in the banner. That
  decision is recorded in the history and survives a re-run of extraction.

### 6. Cross verification and long PDFs
**Checking invoices against your records.** Switch the upload toggle to **Reference records** and upload what
you want invoices checked against:

| Reference | Example | What is compared |
|---|---|---|
| Supplier statement or purchase order (PDF, scan) | the vendor's copy of an invoice | vendor, dates, currency, subtotal, tax, total and every line item |
| Accounting export (CSV, Excel) | one row per invoice line | the same, line by line |
| Ledger (Excel, CSV with one row per invoice) | the accounts payable list | invoice number, vendor, date, currency and amount per row |

Records are paired with invoices by invoice number (ignoring dashes, spaces and case), and only when the
vendor agrees. Order does not matter: references can be uploaded before or after the invoices, and everything
is re-checked whenever either side is uploaded, corrected or deleted.

- On an invoice, the **Cross verification** box lists each record it was checked against, **Matches** or
  **Doesn't match**, and every difference side by side (for example "total 97,364.54 here, 97,430.54 on
  statement_2.pdf", or "'Home nursing visit': unit price 54.14 vs 59.14"). A different amount, tax or total
  puts the invoice in **Needs review**.
- Opening a **ledger** shows the reconciliation: how many rows match, which rows have a different amount (with
  the invoice they point to), which rows have **no invoice uploaded**, and which uploaded invoices are **not in
  the ledger**.
- Reference records are not counted as invoices: they are never flagged as duplicates of the invoices they
  confirm.

**Long PDFs.** A PDF with several invoices is split wherever the invoice number changes. Pages without an
invoice number (terms and conditions, a second page of line items) stay with the invoice before them. The
original file shows **Split into invoices** and a table of the parts with their page ranges; each part is
extracted, checked and reviewed like any other invoice, and its preview shows only its own pages. Deleting the
original deletes its parts.

### 7. Search
Open **Search** and type what you're looking for: a vendor, an invoice number, a service, an amount.

- **Hybrid** (the default) combines both methods below, and is the one to use day to day.
- **Keyword** finds exact words and numbers, such as `INV-2024-0042` or `Sunrise`.
- **Semantic** finds invoices by meaning, even with different wording: "physical therapy" finds
  "physiotherapy session".

Matching words are highlighted. Click a result to open it.

### 8. Get the data out
- **View JSON** on any invoice shows the structured result: fields, line items, confidence, check results,
  duplicate information and source. This is the format other systems (accounting, payments) would consume.
- Every action in the app is also available through the REST API. The interactive API documentation is at
  https://careguide-api-6qfv.onrender.com/docs. Upload with `POST /api/documents`, get results from
  `GET /api/documents/{id}/json`, search with `GET /api/search?q=...`. Upload reference records with the
  extra form field `role=reference`; a ledger's reconciliation is at `GET /api/documents/{id}/reconciliation`.

## Suggested way for a team to use it

1. Upload the day's invoices in one batch.
2. Upload the matching purchase orders or statements, and the current ledger export, as **Reference records**.
3. Filter by **Needs review** and work down the list: fix what was misread, settle duplicates, and chase
   invoices that disagree with the supplier's statement or the ledger.
4. Open the ledger to see rows with no invoice yet and invoices nobody booked.
5. Optionally spot-check **Processed** invoices, and approve them so they move to **Reviewed**.
6. Use **Search** to answer questions such as "what did we pay Sunrise Physio last month" or "any invoices for
   wheelchair rental".

## Limits of the live demo

- **Public, no login.** Anyone with the link can see, upload, change or delete documents. Upload only sample or
  test invoices, never real patient or payment data.
- **Sample data.** The demo starts with synthetic samples: 9 invoices (a wrong total, a scan, a photo, a
  spreadsheet and duplicates), the cross verification set (6 invoices, two supplier statements, a CSV export
  and a ledger: open `ledger.xlsx`, `invoice_2_modern.pdf` or the **Cross-check mismatch** filter) and
  `bundle_8_invoices.pdf`, a 10-page PDF split into 8 invoices. More samples are in the repository's
  `samples/` folders.
- **First load after a quiet spell.** The API runs on a free server that sleeps after 15 minutes without
  visitors. The first request after that takes about a minute; after that it is fast.
- **Small free server.** The demo API has 512 MB of memory and one worker, so it accepts files up to 50 MB and
  processes one document at a time. A 1,000-page scanned PDF would take a long while there; the measured
  speeds are in [`EVALUATION.md`](EVALUATION.md).
- **Free database.** The demo's database expires on 14 January 2027.
- **No AI service connected.** Extraction runs entirely on free local components. Connecting Claude or a local
  model is a configuration setting (see the README); it has not been tested against a live API key in this demo.
- **Accuracy.** Measured on labelled test sets: about 99% of header fields (vendor, number, dates, amounts) are
  correct, both on the development set and on a held-out set the system had never seen. Line items: 98.5% on the
  development set, 94–98% on the held-out set. Scans and photos are the weakest, so check those more carefully.
  See [`EVALUATION.md`](EVALUATION.md).
