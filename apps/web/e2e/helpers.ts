import { expect, Page } from "@playwright/test";
import { execFileSync, spawn } from "node:child_process";
import { readFileSync } from "node:fs";
import { join } from "node:path";

/** Sign in as a new user; every test uses its own people, so tests do not depend on each other. */
export async function signIn(page: Page, name: string) {
  // the server allows a few sign-ins per minute from one address; every test person has their own address
  const byte = () => Math.floor(Math.random() * 256);
  await page.context().setExtraHTTPHeaders({ "X-Forwarded-For": `10.${byte()}.${byte()}.${byte()}` });
  await page.goto("/");
  await page.getByLabel("email").fill(`${name.toLowerCase().replace(/\s/g, "")}@gmail.com`);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByLabel("your name").fill(name);
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.locator(".sidebar-foot .user")).toHaveText(name);
}

/** Run one statement and wait for its answer, so the next step never starts before it is done. */
export async function runSql(page: Page, sql: string) {
  await page.goto(`/sql?q=${encodeURIComponent(sql)}`);
  await expect(page.locator(".monaco-editor").first()).toBeVisible();
  const answer = page.waitForResponse(
    (r) => r.url().endsWith("/api/2.0/sql/statements") && r.request().method() === "POST",
  );
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await (await answer).finished();
}

const home = process.env.LB_E2E_HOME!; // set by playwright.config.ts

/** Sign in with the admin token that the server wrote into its data folder. */
export async function signInAsAdmin(page: Page) {
  const token = readFileSync(join(home, "admin_token"), "utf-8").trim();
  await page.addInitScript((t) => localStorage.setItem("lb_token", t), token);
  await page.goto("/");
}

/** Another "VM": a worker of its own that shares the data folder of the server. Returns a function that stops it. */
export async function startWorker(vm: string, queues = ["etl", "heavy"]) {
  const env = { ...process.env, LITEBRICKS_VM: vm };
  const p = spawn(
    "litebricks",
    ["--home", home, "worker", "--concurrency", "2", ...queues.flatMap((q) => ["--queue", q])],
    { env },
  );
  await new Promise<void>((ready, failed) => {
    p.stdout.on("data", (text) => String(text).includes("LiteBricks worker") && ready());
    p.once("exit", (code) => failed(new Error(`the worker ended with ${code}`)));
  });
  return () => p.kill("SIGTERM");
}

/** Queries from long ago, for the clean-up. */
export function addOldQueries(count: number) {
  const code = `import sqlite3, sys
c = sqlite3.connect(sys.argv[1], timeout=20)
c.executemany("INSERT INTO query_history(id, principal, statement, status, started_at) VALUES (?,?,?,?,?)",
  [(f"old{i}", "admin", "SELECT 1", "SUCCEEDED", "2020-01-01T00:00:00+00:00") for i in range(int(sys.argv[2]))])
c.commit()`;
  execFileSync("python3", ["-c", code, join(home, "metastore.db"), String(count)]);
}
