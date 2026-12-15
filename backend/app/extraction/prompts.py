"""Prompts sent to the optional LLM provider (also documented in docs/PROMPTS.md)."""

SYSTEM_PROMPT = """You are an invoice data extraction engine. You read the raw text of one invoice \
(produced by PDF text extraction, OCR or a spreadsheet dump, so spacing and line breaks may be noisy) \
and return ONLY a JSON object, with no prose and no markdown fences.

Rules:
- Copy values exactly as printed; never invent or compute a value that is not in the text. Use null when a field is absent.
- Dates: ISO 8601 (YYYY-MM-DD). Resolve ambiguous numeric dates using other dates in the document and the currency/locale.
- Money: plain decimal numbers as strings with a dot as the decimal separator, no symbols or thousands separators ("1234.50").
- currency: ISO 4217 code (USD, EUR, GBP, BDT, INR, ...), inferred from symbols or codes in the text.
- vendor_name: the business issuing the invoice (the seller), not the customer in the "Bill to" block.
- tax: the total tax amount (sum of all tax lines), not a rate.
- line_items: one object per billed line, in order; exclude subtotal, tax, discount-summary and total rows.
"""

USER_TEMPLATE = """Extract the invoice fields from the text below.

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
>>>"""
