import { expect, Page, test } from "@playwright/test";
import fs from "fs";
import path from "path";

const SAMPLES = path.resolve(__dirname, "../../samples/files");
const CROSS = path.resolve(__dirname, "../../samples/crosscheck");
const OUT = path.resolve(__dirname, "../../demo/walkthrough.webm");

async function caption(page: Page, text: string, ms = 2200) {
  await page.evaluate((t) => {
    let el = document.getElementById("__caption");
    if (!el) {
      el = document.createElement("div");
      el.id = "__caption";
      el.style.cssText = "position:fixed;left:50%;bottom:28px;transform:translateX(-50%);z-index:9999;max-width:80%;" +
        "background:rgba(15,23,42,.92);color:#fff;font:500 18px/1.4 system-ui;padding:12px 20px;border-radius:10px;pointer-events:none";
      document.body.appendChild(el);
    }
    el.textContent = t;
  }, text);
  await page.waitForTimeout(ms);
}

const API = process.env.API_URL || "http://localhost:8000";

test.beforeAll(async ({ request }) => {
  // start from an empty document list so the recording is reproducible
  const docs = await (await request.get(`${API}/api/documents`)).json();
  for (const d of docs) await request.delete(`${API}/api/documents/${d.id}`);
});

test("walkthrough", async ({ page }) => {
  await page.goto("/");
  await caption(page, "CareGuide Document Intelligence: upload invoices in any format", 3000);

  await page.getByTestId("file-input").setInputFiles([
    "01_classic.pdf", "12_modern_scanned.pdf", "18_minimal_photo.jpg", "21_xlsx.xlsx", "24_csv-export.csv",
    "05_minimal.pdf", "27_classic_badtotal.pdf", "30_dup_exact_copy.pdf", "32_dup_export.csv",
  ].map((f) => path.join(SAMPLES, f)));
  await caption(page, "Text PDF, scanned PDF, phone photo, Excel and CSV: each upload returns a job id and is processed by the background worker", 3500);
  await expect(page.locator('[data-status="queued"], [data-status="processing"]')).toHaveCount(0, { timeout: 180_000 });
  await caption(page, "Processed: fields extracted, totals validated, duplicates flagged", 3500);

  await page.getByRole("button", { name: /Needs review/ }).click();
  await caption(page, "Filter to the invoices that need a human", 2500);
  await page.getByRole("button", { name: /^All/ }).click();

  await page.getByRole("link", { name: "12_modern_scanned.pdf" }).click();
  await caption(page, "A scanned PDF: Tesseract OCR, then layout-aware rules extract the fields and line items", 4000);
  await page.getByRole("button", { name: "Extracted text" }).click();
  await caption(page, "The OCR text the extractor worked from", 3000);
  await page.getByRole("button", { name: "Original" }).click();
  await page.goBack();

  await page.getByRole("link", { name: "27_classic_badtotal.pdf" }).click();
  await caption(page, "This invoice's printed total doesn't equal subtotal + tax, so validation flags it", 4000);
  const subtotal = Number(await page.getByLabel("Subtotal").inputValue());
  const tax = Number(await page.getByLabel("Tax", { exact: true }).inputValue());
  await page.getByLabel("Total", { exact: true }).click();
  await page.getByLabel("Total", { exact: true }).fill((subtotal + tax).toFixed(2));
  await page.getByLabel("Note (optional)").fill("Total corrected after checking with vendor");
  await caption(page, "The reviewer corrects the total and saves", 2500);
  await page.getByRole("button", { name: "Save corrections" }).click();
  await expect(page.getByTestId("issues-ok")).toBeVisible();
  await page.getByTestId("history").scrollIntoViewIfNeeded();
  await caption(page, "Checks re-run, status becomes Reviewed, and the edit is kept in the correction history", 4000);
  await page.getByRole("link", { name: "View JSON" }).hover();
  await caption(page, "The structured JSON for every invoice is available from the API", 2500);

  await page.goto("/");
  await page.getByRole("link", { name: "32_dup_export.csv" }).click();
  await expect(page.getByTestId("duplicate-banner")).toBeVisible();
  await caption(page, "Duplicate detection: the same invoice re-sent as a CSV export is matched on vendor, number, total and date", 4500);
  await page.getByTestId("not-duplicate").hover();
  await caption(page, "If the reviewer knows it is a separate invoice (say, a repeat monthly charge), one click clears the flag", 3500);
  await page.getByTestId("not-duplicate").click();
  await expect(page.getByTestId("duplicate-banner")).toHaveCount(0);
  await page.getByTestId("history").scrollIntoViewIfNeeded();
  await caption(page, "The flag is gone and the decision is recorded in the history with who made it", 3500);

  // ---- cross verification
  await page.goto("/");
  await page.getByTestId("file-input").setInputFiles(fs.readdirSync(path.join(CROSS, "invoices")).sort().map((f) => path.join(CROSS, "invoices", f)));
  await caption(page, "Cross verification: upload six more invoices...", 2500);
  await expect(page.locator('[data-status="queued"], [data-status="processing"]')).toHaveCount(0, { timeout: 180_000 });
  await page.getByTestId("role-reference").click();
  await caption(page, "...then the records to check them against: a supplier statement (PDF), an accounting export (CSV) and the payables ledger (Excel)", 4500);
  await page.getByTestId("file-input").setInputFiles(fs.readdirSync(path.join(CROSS, "references")).sort().map((f) => path.join(CROSS, "references", f)));
  await expect(page.locator('[data-status="queued"], [data-status="processing"]')).toHaveCount(0, { timeout: 180_000 });
  await page.getByRole("button", { name: /Cross-check mismatch/ }).click();
  await caption(page, "Invoices that disagree with a reference record are flagged and sent for review", 3500);
  await page.getByRole("link", { name: "invoice_2_modern.pdf" }).click();
  await page.getByTestId("cross-checks").scrollIntoViewIfNeeded();
  await caption(page, "PDF vs PDF: the supplier's statement prices one line differently, so that line, the subtotal, tax and total all differ", 5000);
  await caption(page, "The same invoice matches its row in the ledger", 2500);
  await page.goto("/");
  await page.getByRole("link", { name: "ledger.xlsx" }).click();
  await expect(page.getByTestId("reconciliation")).toBeVisible();
  await caption(page, "PDF vs Excel: the ledger is reconciled row by row against the uploaded invoices", 3500);
  await page.locator('[data-testid="ledger-row"][data-status="mismatch"]').scrollIntoViewIfNeeded();
  await caption(page, "One ledger amount is wrong, one ledger row has no invoice, and invoices missing from the ledger are listed", 4500);

  // ---- long multi-invoice PDF
  await page.goto("/");
  await page.getByTestId("role-invoice").click();
  await page.getByTestId("file-input").setInputFiles([path.join(CROSS, "bundle_8_invoices.pdf")]);
  await caption(page, "Long PDFs: one file holding many invoices (the same path handles 1,000-page files)", 3500);
  await expect(page.locator('[data-status="queued"], [data-status="processing"]')).toHaveCount(0, { timeout: 180_000 });
  await page.getByRole("link", { name: "bundle_8_invoices.pdf" }).click();
  await expect(page.getByTestId("bundle-parts")).toBeVisible();
  await caption(page, "It is read page by page and split wherever the invoice number changes; terms pages stay with their invoice", 4500);
  await page.getByTestId("bundle-part").nth(2).getByRole("link").click();
  await caption(page, "Each part is extracted, validated and reviewed as its own invoice, previewing only its pages", 4000);

  await page.getByRole("link", { name: "Search" }).click();
  await page.getByLabel("Search", { exact: true }).fill("physiotherapy");
  await page.getByRole("radio", { name: "Keyword" }).click();
  await page.getByRole("button", { name: "Search" }).click();
  await expect(page.getByTestId("search-results")).toBeVisible();
  await caption(page, "Keyword search: Postgres full-text search with highlighted matches", 3500);
  await page.getByLabel("Search", { exact: true }).fill("mobility equipment for elderly patients");
  await page.getByRole("radio", { name: "Semantic" }).click();
  await page.getByRole("button", { name: "Search" }).click();
  await expect(page.getByTestId("search-results")).toBeVisible();
  await caption(page, "Semantic search: local all-MiniLM-L6-v2 embeddings in pgvector, no API key needed", 4000);
  await caption(page, "That's the full flow: ingest, extract, validate, deduplicate, cross-verify, review, search", 3000);

  const video = page.video();
  await page.context().close();
  if (video) {
    fs.mkdirSync(path.dirname(OUT), { recursive: true });
    await video.saveAs(OUT);
  }
});
