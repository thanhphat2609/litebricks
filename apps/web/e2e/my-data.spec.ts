import { expect, test } from "@playwright/test";
import { runSql, signIn } from "./helpers";

test("a new user has their own database, and others see it only after sharing", async ({ browser }) => {
  const lan = await (await browser.newContext()).newPage();
  const minh = await (await browser.newContext()).newPage();

  await signIn(lan, "Lan Anh");
  await lan.goto("/catalog");
  await expect(lan.getByText("My data")).toBeVisible();
  for (const s of ["raw", "silver", "gold"]) await expect(lan.getByRole("treeitem", { name: s })).toBeVisible();

  await runSql(lan, "CREATE TABLE lan_anh.gold.sales AS SELECT 4711 AS amount");
  await runSql(lan, "SELECT * FROM lan_anh.gold.sales");
  await expect(lan.getByRole("cell", { name: "4711" })).toBeVisible();

  await signIn(minh, "Minh");
  await minh.goto("/catalog");
  await expect(minh.getByText("My data")).toBeVisible();
  await expect(minh.getByText("lan_anh")).toHaveCount(0);
  await runSql(minh, "SELECT * FROM lan_anh.gold.sales");
  await expect(minh.locator(".error-box")).toBeVisible();

  await lan.goto("/catalog");
  await lan.getByRole("treeitem", { name: "gold" }).getByLabel("expand").click();
  await lan.getByRole("treeitem", { name: "sales" }).locator(".label").click();
  await lan.getByRole("tab", { name: "Permissions" }).click();
  await lan.getByLabel("principal").first().selectOption("minh");
  await lan.getByRole("button", { name: "Share" }).click();
  await expect(lan.getByRole("cell", { name: "SELECT" })).toBeVisible();

  await runSql(minh, "SELECT * FROM lan_anh.gold.sales");
  await expect(minh.getByRole("cell", { name: "4711" })).toBeVisible();
  await minh.goto("/catalog");
  await expect(minh.getByText("Shared with me")).toBeVisible();
  await expect(minh.getByRole("treeitem", { name: "lan_anh" })).toBeVisible();
});

test("small files of a table are joined with one click", async ({ page }) => {
  await signIn(page, "Files");
  await runSql(page, "CREATE TABLE files.raw.events AS SELECT 1 AS x");
  await runSql(page, "INSERT INTO files.raw.events VALUES (2)");
  await runSql(page, "INSERT INTO files.raw.events VALUES (3)");
  await page.goto("/catalog");
  await page.getByRole("treeitem", { name: "raw" }).getByLabel("expand").click();
  await page.getByRole("treeitem", { name: "events" }).locator(".label").click();
  await page.getByRole("tab", { name: "Details" }).click();
  const files = page.locator("dl.kv div", { has: page.getByText("Files", { exact: true }) });
  await expect(files).toContainText("3");
  await files.getByRole("button", { name: "Join small files" }).click();
  await expect(files.getByRole("button")).toHaveCount(0);
  await expect(files).toContainText("1");
});
