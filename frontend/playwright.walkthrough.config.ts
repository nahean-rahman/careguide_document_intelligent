import { defineConfig } from "@playwright/test";

// Records demo/walkthrough.webm: `npm run walkthrough` with the stack running.
export default defineConfig({
  testDir: "./e2e",
  testMatch: /walkthrough\.spec\.ts/,
  timeout: 600_000,
  expect: { timeout: 120_000 },
  reporter: [["list"]],
  outputDir: "./test-results/walkthrough",
  use: {
    baseURL: process.env.BASE_URL || "http://localhost:3000",
    viewport: { width: 1440, height: 900 },
    video: { mode: "on", size: { width: 1440, height: 900 } },
    launchOptions: { slowMo: 250 },
    trace: "off",
  },
});
