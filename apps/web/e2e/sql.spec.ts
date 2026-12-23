import { expect, test } from "@playwright/test";
import { runSql, signIn } from "./helpers";

const LONG = "SELECT count(*) FROM range(10000000) a, range(1000000) b WHERE a.range + b.range = 3";

test("the SQL editor keeps several queries", async ({ page }) => {
  await signIn(page, "Tina Tabs");
  await runSql(page, "SELECT 11 AS first_one");
  await expect(page.locator(".result-box tbody td").last()).toHaveText("11");
  await page.getByRole("tab", { name: "Query 1" }).dblclick();
  await page.getByLabel("Query name").fill("small");
  await page.keyboard.press("Enter");

  // a query from another page opens beside it and does not replace it
  await page.goto("/sql?q=SELECT%2022");
  await expect(page.getByRole("tab")).toHaveText(["small", "Query 1"]);
  await expect(page.locator(".view-lines")).toContainText("SELECT 22");
  await expect(page).toHaveURL(/\/sql$/);
});

test("Stop ends a long query while another tab goes on", async ({ page }) => {
  await signIn(page, "Stan Stop");
  await page.goto(`/sql?q=${encodeURIComponent(LONG)}`);
  await expect(page.locator(".view-lines")).toContainText("range");
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.getByRole("button", { name: /^(loading )?Stop$/ })).toBeVisible();

  await page.getByRole("button", { name: "New query" }).click();
  await page.locator(".monaco-editor").first().click();
  await page.keyboard.insertText("SELECT 7 AS seven");
  await page.keyboard.press("Control+Enter");
  await expect(page.locator(".result-box tbody td").last()).toHaveText("7");

  await page.getByRole("tab", { name: "Query 1" }).click();
  await page.getByRole("button", { name: /^(loading )?Stop$/ }).click();
  await expect(page.locator(".result-box")).toContainText("Query stopped");
  await page.getByRole("tab", { name: "Query 2" }).click();
  await expect(page.locator(".result-box tbody td").last()).toHaveText("7");

  await page.reload(); // the text of the tabs is kept
  await expect(page.locator(".view-lines")).toContainText("SELECT 7 AS seven");
  await page.getByRole("button", { name: "Close Query 2" }).click();
  await page.getByRole("button", { name: "Close query" }).last().click();
  await expect(page.getByRole("tab")).toHaveText(["Query 1"]);
});

test("every statement has its result, which can be searched and sorted", async ({ page }) => {
  await signIn(page, "Rita Result");
  await runSql(
    page,
    "SELECT * FROM (VALUES (2, 'pear'), (10, 'apple'), (NULL, 'fig')) t(amount, fruit); SELECT 5 AS five",
  );
  const cells = (column: number) => page.locator(`.result-box tbody td:nth-child(${column + 1})`);
  await expect(cells(1)).toHaveText(["5"]);
  await page.getByRole("tab", { name: "1 SELECT" }).click();
  await expect(cells(2)).toHaveText(["pear", "apple", "fig"]);
  await page.getByTitle("Sort by amount").click();
  await expect(cells(1)).toHaveText(["2", "10", "NULL"]);
  await page.getByTitle("Sort by amount").click();
  await expect(cells(1)).toHaveText(["10", "2", "NULL"]);
  await page.getByLabel("Search in the result").fill("PEA");
  await expect(cells(2)).toHaveText(["pear"]);
  const file = page.waitForEvent("download");
  await page.getByRole("button", { name: "CSV" }).click();
  expect((await file).suggestedFilename()).toBe("result.csv");
});
