import { defineConfig } from "@playwright/test";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

// Starts a real server with an empty data folder and email sign-in. Build the UI first: npm run build
const port = Number(process.env.LB_E2E_PORT ?? 8199);
process.env.LB_E2E_HOME ??= mkdtempSync(join(tmpdir(), "lb-e2e-"));

export default defineConfig({
  testDir: "e2e",
  globalSetup: process.env.SCREENSHOTS ? "./e2e/workers.ts" : undefined, // the pictures show a master and two workers
  timeout: 60_000,
  expect: { timeout: 15_000 },
  workers: 1,
  use: { actionTimeout: 15_000, baseURL: `http://127.0.0.1:${port}`, screenshot: "only-on-failure" },
  webServer: {
    command: `litebricks --home "${process.env.LB_E2E_HOME}" serve --port ${port}`,
    url: `http://127.0.0.1:${port}/api/health`,
    env: { LITEBRICKS_AUTH_MODE: "email", LITEBRICKS_ALLOWED_EMAIL_DOMAINS: "gmail.com" },
  },
});
