import { expect, test } from "@playwright/test";
import path from "path";

const SAMPLES = path.resolve(__dirname, "../../samples/files");

test("upload -> background processing -> review & correct -> search", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Documents" })).toBeVisible();

  // An invoice whose printed total is wrong, plus a spreadsheet.
  await page.getByTestId("file-input").setInputFiles([
    path.join(SAMPLES, "27_classic_badtotal.pdf"),
    path.join(SAMPLES, "23_csv-export.csv"),
  ]);
  await expect(page.getByRole("status")).toContainText("Queued 2 files");

  const bad = page.locator('[data-testid="document-row"][data-filename="27_classic_badtotal.pdf"]').first();
  await expect(bad.getByTestId("status")).toHaveAttribute("data-status", "needs_review");
  const csv = page.locator('[data-testid="document-row"][data-filename="23_csv-export.csv"]').first();
  await expect(csv.getByTestId("status")).toHaveAttribute("data-status", "processed");

  // Review screen shows the validation error.
  await bad.getByRole("link", { name: "27_classic_badtotal.pdf" }).click();
  await expect(page.getByTestId("issues")).toContainText("but total is");
  const subtotal = Number(await page.getByLabel("Subtotal").inputValue());
  const tax = Number(await page.getByLabel("Tax", { exact: true }).inputValue());
  await expect(page.getByTestId("line-item").first()).toBeVisible();

  // Correct the total; checks re-run and the edit is recorded.
  await page.getByLabel("Total", { exact: true }).fill((subtotal + tax).toFixed(2));
  await page.getByLabel("Reviewer").fill("e2e-bot");
  await page.getByRole("button", { name: "Save corrections" }).click();
  await expect(page.getByRole("status")).toContainText("Corrections saved");
  await expect(page.getByTestId("issues-ok")).toBeVisible();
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
