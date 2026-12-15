import { expect, test } from "@playwright/test";
import fs from "fs";
import path from "path";

const SAMPLES = path.resolve(__dirname, "../../samples/files");

test("upload -> background processing -> review & correct -> search", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Documents" })).toBeVisible();

  // An invoice whose printed total is wrong, plus a spreadsheet. Unique names, so the test
  // also works against a database that already holds the samples (e.g. the live demo).
  const run = Date.now().toString(36);
  const BAD = `smoke-${run}-badtotal.pdf`, CSV = `smoke-${run}-export.csv`;
  await page.getByTestId("file-input").setInputFiles([
    { name: BAD, mimeType: "application/pdf", buffer: fs.readFileSync(path.join(SAMPLES, "27_classic_badtotal.pdf")) },
    { name: CSV, mimeType: "text/csv", buffer: fs.readFileSync(path.join(SAMPLES, "23_csv-export.csv")) },
  ]);
  await expect(page.getByRole("status")).toContainText("Queued 2 files");

  const bad = page.locator(`[data-testid="document-row"][data-filename="${BAD}"]`);
  await expect(bad.getByTestId("status")).toHaveAttribute("data-status", "needs_review");
  const csv = page.locator(`[data-testid="document-row"][data-filename="${CSV}"]`);
  // "processed", or "needs_review" when the database already holds this sample (duplicate).
  await expect(csv.getByTestId("status")).toHaveAttribute("data-status", /^(processed|needs_review)$/);

  // Review screen shows the validation error.
  await bad.getByRole("link", { name: BAD }).click();
  await expect(page.getByTestId("issues")).toContainText("but total is");
  const subtotal = Number(await page.getByLabel("Subtotal").inputValue());
  const tax = Number(await page.getByLabel("Tax", { exact: true }).inputValue());
  await expect(page.getByTestId("line-item").first()).toBeVisible();

  // Correct the total; checks re-run and the edit is recorded.
  await page.getByLabel("Total", { exact: true }).fill((subtotal + tax).toFixed(2));
  await page.getByLabel("Reviewer").fill("e2e-bot");
  await page.getByRole("button", { name: "Save corrections" }).click();
  await expect(page.getByRole("status")).toContainText("Corrections saved");
  await expect(page.getByText("but total is")).toHaveCount(0);
  // Against a database that already holds this sample (e.g. the live demo) the upload is,
  // correctly, a possible duplicate: the reviewer decides it is a separate invoice.
  if (await page.getByTestId("duplicate-banner").isVisible()) {
    await page.getByTestId("not-duplicate").click();
    await expect(page.getByRole("status")).toContainText("not a duplicate");
  }
  await expect(page.getByTestId("history")).toContainText("total");
  await expect(page.getByTestId("history")).toContainText("e2e-bot");
  await expect(page.locator("h1").getByTestId("status")).toHaveAttribute("data-status", "reviewed");

  // Keyword and semantic search find it.
  const vendor = await page.getByLabel("Vendor").inputValue();
  await page.getByRole("link", { name: "Search" }).click();
  await page.getByLabel("Search", { exact: true }).fill(vendor);
  await page.getByRole("button", { name: "Search" }).click();
  await expect(page.getByTestId("search-results")).toContainText(vendor);
  await page.getByRole("radio", { name: "Semantic" }).click();
  await expect(page.getByTestId("search-results").locator("li").first()).toBeVisible();
});

test("error paths: unsupported type is rejected, corrupt file is marked failed", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("file-input").setInputFiles({ name: "notes.docx", mimeType: "application/msword", buffer: Buffer.from("hello") });
  await expect(page.getByRole("status")).toContainText("Unsupported file type");

  await page.getByTestId("file-input").setInputFiles({ name: "broken-e2e.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4 not a pdf") });
  const row = page.locator('[data-testid="document-row"][data-filename="broken-e2e.pdf"]').first();
  await expect(row.getByTestId("status")).toHaveAttribute("data-status", "failed");
  await row.getByRole("link", { name: "broken-e2e.pdf" }).click();
  await expect(page.getByText("could not be opened as a PDF")).toBeVisible();
  await expect(page.getByText("No preview: the file could not be opened")).toBeVisible();
});

test.describe("phone width", () => {
  test.use({ viewport: { width: 375, height: 812 }, isMobile: true, hasTouch: true });

  test("documents list and review screen fit a 375 px phone", async ({ page }) => {
    const fits = () => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    await page.goto("/");
    await expect(page.getByRole("heading", { name: "Documents" })).toBeVisible();
    const card = page.getByTestId("document-card").first();
    await expect(card).toBeVisible(); // cards replace the table on phones
    await expect(page.getByTestId("documents-table")).toBeHidden();
    expect(await fits()).toBeLessThanOrEqual(0);
    // tap targets in the header are at least 44 px tall on touch screens
    const nav = await page.getByRole("link", { name: "Search" }).boundingBox();
    expect(nav!.height).toBeGreaterThanOrEqual(44);

    await card.getByRole("link").click();
    await expect(page).toHaveURL(/\/documents\//);
    await expect(page.getByRole("link", { name: "← Documents" })).toBeVisible();
    expect(await fits()).toBeLessThanOrEqual(0);

    await page.goto("/search");
    expect(await fits()).toBeLessThanOrEqual(0);
  });
});
