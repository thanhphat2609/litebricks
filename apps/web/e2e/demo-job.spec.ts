import { execFileSync } from "node:child_process";
import { mkdtempSync, readdirSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, Page, test } from "@playwright/test";
import { runSql, signIn } from "./helpers";

const FOLDER = "../../infrastructure/non-prod/example-sources/notebooks";
const TASKS: Record<string, string[]> = {
  load_orders: [],
  load_customers: [],
  load_products: [],
  clean_orders: ["load_orders"],
  clean_customers: ["load_customers"],
  clean_products: ["load_products"],
  gold_daily_sales: ["clean_orders", "clean_products"],
  gold_revenue_by_country: ["clean_orders", "clean_customers", "clean_products"],
};
const node = (page: Page, name: string) =>
  page.locator(".dag-node").filter({ has: page.locator("strong", { hasText: new RegExp(`^${name}$`) }) });

/** The admin adds the three source databases; the user may use the named ones. */
async function connections(page: Page, folder: string, allowed: string[]) {
  await page.goto("/");
  await page.getByLabel("email").fill("admin@gmail.com");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.locator(".sidebar-foot .user")).toContainText("admin");
  for (const c of ["shop_mysql", "crm_postgres", "erp_sqlserver"]) {
    await runSql(page, `CREATE CONNECTION ${c} TYPE sqlite OPTIONS (path '${folder}/${c}.db')`);
    await expect(page.locator(".app")).toContainText(/created/i);
  }
  await grant(page, allowed);
}
async function grant(page: Page, names: string[]) {
  for (const c of names) {
    await runSql(page, `GRANT USE CONNECTION ON CONNECTION ${c} TO demo`);
    await expect(page.locator(".app")).toContainText(/granted/i);
  }
}

test("the nightly demo job is made by clicking; repair runs only what failed", async ({ browser }) => {
  test.setTimeout(120_000);
  const folder = mkdtempSync(join(tmpdir(), "lb-sources-"));
  execFileSync("python", ["e2e/sources.py", folder]);
  const page = await (await browser.newContext()).newPage();
  const admin = await (await browser.newContext()).newPage();
  await signIn(page, "Demo");
  await connections(admin, folder, ["shop_mysql", "crm_postgres"]); // one is forgotten

  await page.goto("/workspace");
  await page.getByLabel("Import files").setInputFiles(
    readdirSync(FOLDER).map((name) => ({
      name,
      mimeType: "text/plain",
      buffer: Buffer.from(readFileSync(join(FOLDER, name), "utf8").replace("dbo.products", "products")),
    })),
  );
  await expect(page.locator(".tree").getByText("load_products", { exact: true })).toBeVisible();

  await page.goto("/jobs");
  await page.getByRole("button", { name: "Create job" }).click();
  await page.getByLabel("Job name").fill("nightly_sales");
  for (const [name, after] of Object.entries(TASKS)) {
    await page.getByRole("button", { name: "Add task", exact: true }).click();
    await page.getByLabel("Notebook").selectOption({ label: `Users/demo/${name}` });
    await expect(page.getByLabel("Task name")).toHaveValue(name);
    for (const d of after) await page.locator(".task-panel").getByLabel(d, { exact: true }).check();
  }
  await page.getByLabel("Schedule").selectOption({ label: "Daily at 02:00" });
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/editor.png`, fullPage: true });
  await page.getByRole("button", { name: "Create job" }).click();
  await expect(page.getByText("Daily at 02:00")).toBeVisible();

  await page.getByRole("button", { name: "Run now" }).click();
  await expect(page.locator("h1")).toContainText("FAILED", { timeout: 60_000 });
  await expect(page.getByRole("button", { name: "Repair run (4 tasks)" })).toBeInViewport(); // no jump to the log
  await expect(node(page, "load_products")).toContainText("FAILED");
  for (const skipped of ["clean_products", "gold_daily_sales", "gold_revenue_by_country"])
    await expect(node(page, skipped)).toContainText("SKIPPED");
  await expect(page.getByLabel("task log")).toContainText("USE CONNECTION"); // the failed task is shown first
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/failed.png`, fullPage: true });
  const run = () =>
    page.evaluate(async () => {
      const r = await fetch(`/api/2.1/jobs/runs/${location.pathname.split("/").pop()}`, {
        headers: { Authorization: `Bearer ${localStorage.getItem("lb_token")}` },
      });
      return Object.fromEntries(
        (await r.json()).tasks.map((t: { task_key: string; started_at: string }) => [t.task_key, t.started_at]),
      ) as Record<string, string>;
    });
  const before = await run();

  await grant(admin, ["erp_sqlserver"]);
  await page.getByRole("button", { name: "Repair run (4 tasks)" }).click();
  await expect(page.locator("h1")).toContainText("SUCCESS", { timeout: 60_000 });
  const after = await run();
  const again = Object.keys(TASKS)
    .filter((k) => before[k] !== after[k])
    .sort();
  expect(again).toEqual(["clean_products", "gold_daily_sales", "gold_revenue_by_country", "load_products"]);
  await expect(node(page, "clean_customers")).toContainText("Polars");
  await node(page, "gold_daily_sales").click();
  await expect(page.locator("tr", { hasText: "no_negative_revenue" })).toContainText("SUCCESS");
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/repaired.png`, fullPage: true });

  await expect(node(page, "clean_customers")).toContainText(/SQL .*B · Python .*B/); // the memory of both engines
  await page.goto("/compute");
  await expect(page.locator("tr", { hasText: "clean_customers" })).toContainText("nightly_sales");
  await expect(page.locator("tr", { hasText: "on average" })).toContainText("etl");

  await runSql(page, "SELECT sum(revenue) AS total FROM gold.daily_sales");
  await expect(page.locator(".grid tbody td").last()).toHaveText("30");
});
