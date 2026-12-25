import { expect, Page, test } from "@playwright/test";
import { addOldQueries, runSql, signInAsAdmin } from "./helpers";

// Pictures for the docs: `npm run screenshots`. Runs after demo-job.spec.ts, which makes the data they show.
const OUT = "../../docs/images";
test.skip(!process.env.SCREENSHOTS, "only for the docs");

async function signIn(page: Page, email: string) {
  await page.goto("/");
  await page.getByLabel("email").fill(email);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.locator(".sidebar-foot .user").waitFor();
}

test("pictures for the docs", async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: 2 });
  const page = await context.newPage();
  const shoot = async (name: string) => {
    await expect(page.locator(".spinner")).toHaveCount(0);
    await page.waitForTimeout(500); // fonts and the code editor
    await page.screenshot({ path: `${OUT}/ui-${name}.png` });
  };
  await signIn(page, "demo@gmail.com");
  await shoot("home");

  await page.goto("/workspace?file=Users/demo/clean_customers.nb.py");
  await page.locator(".nb-cell").first().waitFor();
  await shoot("notebook");

  await page.goto("/jobs");
  await page.getByText("nightly", { exact: false }).first().click();
  await page.locator(".dag-node").first().waitFor();
  await shoot("job");
  await page.goto("/runs");
  await page.locator("table.plain a").first().click();
  await page.locator(".dag-node").first().waitFor();
  await shoot("run");

  await page.goto("/compute");
  await page.locator("tbody tr a").first().waitFor();
  await shoot("compute");

  await page.goto("/catalog");
  await page.getByRole("treeitem", { name: "silver" }).getByLabel("expand").click();
  await page.getByRole("treeitem", { name: "orders" }).locator(".label").click();
  await page.getByRole("tab", { name: "Lineage" }).click();
  await page.locator(".dag-node").first().waitFor();
  await shoot("lineage");

  await runSql(page, "SELECT * FROM gold.daily_sales");
  await shoot("sql");

  await page.getByRole("button", { name: "Dark" }).click();
  await page.goto("/");
  await shoot("home-dark");

  await page.getByRole("button", { name: "Light" }).click();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await shoot("home-phone");

  const wide = await browser.newContext({ viewport: { width: 1280, height: 620 }, deviceScaleFactor: 2 });
  const admin = await wide.newPage();
  await signInAsAdmin(admin);
  for (const _ of [1, 2]) {
    await admin.goto("/jobs");
    await admin.getByText("nightly", { exact: false }).first().click();
    await admin.getByRole("button", { name: "Run now" }).click();
    await expect(admin.locator("h1")).toContainText("SUCCESS", { timeout: 60_000 });
  }
  await admin.setViewportSize({ width: 1280, height: 1080 });
  await admin.goto("/admin?tab=Routing");
  await admin.locator(".bar").first().waitFor();
  await admin.locator(".bar", { hasText: "clean_orders" }).click();
  await admin.waitForTimeout(500);
  await admin.screenshot({ path: `${OUT}/ui-routing.png` });
  await admin.setViewportSize({ width: 1280, height: 620 });

  addOldQueries(2140);
  await admin.goto("/admin?tab=Clean-up");
  await admin.getByRole("button", { name: "Look now" }).click();
  await admin.getByRole("checkbox", { name: /2,140 queries/ }).check();
  await admin.waitForTimeout(500);
  await admin.screenshot({ path: `${OUT}/ui-clean-up.png` });
});
