import { expect, Page, test } from "@playwright/test";
import fs from "fs";
import path from "path";

const SAMPLES = path.resolve(__dirname, "../../samples/files");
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
  await caption(page, "That's the full flow: ingest, extract, validate, deduplicate, review, search", 3000);

  const video = page.video();
  await page.context().close();
  if (video) {
    fs.mkdirSync(path.dirname(OUT), { recursive: true });
    await video.saveAs(OUT);
  }
});
