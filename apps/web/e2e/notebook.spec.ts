import { expect, Page, test } from "@playwright/test";
import { signIn } from "./helpers";

const cell = (page: Page, no: number) => page.locator(".nb-cell").nth(no);
async function write(page: Page, no: number, text: string) {
  await cell(page, no).locator(".monaco-editor").click();
  await page.keyboard.insertText(text);
}

test("a notebook runs SQL and Python cells that share results", async ({ page }) => {
  await signIn(page, "Nora Note");
  await page.goto("/workspace");
  await page.getByRole("button", { name: "New notebook" }).last().click();
  await page.getByPlaceholder("load_orders").fill("first");
  await page.getByRole("button", { name: "OK", exact: true }).click();

  await write(page, 0, "SELECT * FROM (VALUES (1, 10), (1, 5), (2, 7)) t(customer, amount)");
  await cell(page, 0).getByLabel("Result name").fill("orders");
  await page.locator(".nb-add.always").getByRole("button", { name: "Python" }).click();
  await write(
    page,
    1,
    "import polars as pl; total = orders.group_by('customer').agg(pl.col('amount').sum()).sort('customer'); " +
      "print('hello'); total",
  );
  await page.locator(".nb-add.always").getByRole("button", { name: "SQL" }).click();
  await write(
    page,
    2,
    "CREATE OR REPLACE TABLE totals AS SELECT * FROM total; SELECT sum(amount) AS all_of_it FROM totals",
  );

  await expect(cell(page, 0).locator(".engine")).toHaveText("DuckDB");
  await expect(cell(page, 1).locator(".engine")).toHaveText("Polars");
  await page.getByRole("button", { name: "Run all" }).click();
  await expect(cell(page, 1).locator(".nb-out")).toContainText("hello");
  await expect(cell(page, 1).locator(".nb-out tbody tr")).toHaveCount(2);
  await expect(cell(page, 2).locator(".nb-out tbody td").last()).toHaveText("22");

  // the results are still there after a reload, and Python still knows the variables
  await page.reload();
  await page.locator(".tree").getByText("first", { exact: true }).click();
  await expect(cell(page, 2).locator(".nb-out tbody td").last()).toHaveText("22");
  await page.locator(".nb-add.always").getByRole("button", { name: "Python" }).click();
  await write(page, 3, 'import time; print(total.collect().height, "rows"); time.sleep(60)');
  await page.keyboard.press("Control+Enter");
  await expect(cell(page, 3).locator(".nb-out")).toContainText("2 rows");
  await page.getByRole("button", { name: "Stop" }).click();
  await expect(cell(page, 3).locator(".nb-out")).toContainText("Stopped");
});

test("import notebook files into the workspace", async ({ page }) => {
  await signIn(page, "Ivy Import");
  await page.goto("/workspace");
  const folder = "../../infrastructure/non-prod/example-sources/notebooks";
  await page
    .getByLabel("Import files")
    .setInputFiles([`${folder}/clean_customers.nb.py`, `${folder}/load_orders.nb.py`]);
  await page.locator(".tree").getByText("clean_customers", { exact: true }).click();
  await expect(page.locator(".nb-cell .engine")).toHaveText(["Text", "DuckDB", "Polars", "DuckDB"]);
  await expect(cell(page, 0).locator("h1")).toHaveText("Clean customers (Polars)");
});
