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
