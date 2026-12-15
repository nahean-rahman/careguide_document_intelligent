import { defineConfig, devices } from "@playwright/test";

// Expects the web app on BASE_URL and the API it points to already running
// (docker compose up, or the CI job's services).
export default defineConfig({
  testDir: "./e2e",
  testMatch: /smoke\.spec\.ts/,
  timeout: 120_000,
  expect: { timeout: 60_000 },
  retries: process.env.CI ? 1 : 0,
  reporter: [["list"]],
  use: { baseURL: process.env.BASE_URL || "http://localhost:3000", ...devices["Desktop Chrome"], trace: "off" },
});
