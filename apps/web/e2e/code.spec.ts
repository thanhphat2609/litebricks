import { expect, Page, test } from "@playwright/test";
import { runSql, signIn } from "./helpers";

const cell = (page: Page, no: number) => page.locator(".nb-cell").nth(no);
/** Add a cell at the end. It gets the cursor. */
async function add(page: Page, kind: string) {
  await page.locator(".nb-add.always").getByRole("button", { name: kind, exact: true }).click();
  await expect(page.locator(".nb-cell").last().locator(".monaco-editor.focused")).toBeVisible();
}
const more = async (page: Page, no: number, action: string) => {
  await cell(page, no).getByLabel("More for this cell").click();
  await page.getByRole("menuitem", { name: action }).click();
};
const language = (page: Page, no: number, name: string) =>
  cell(page, no).getByLabel("Language", { exact: true }).selectOption({ label: name });
const confirmDelete = (page: Page) =>
  page.getByRole("dialog").getByRole("button", { name: "Delete", exact: true }).click();
async function notebook(page: Page, name: string) {
  await page.goto("/workspace");
  await page.getByRole("button", { name: "New notebook" }).last().click();
  await page.getByPlaceholder("load_orders").fill(name);
  await page.getByRole("button", { name: "OK", exact: true }).click();
  await cell(page, 0).locator(".monaco-editor").click();
}

test("a notebook saves by itself, and a deleted cell can be brought back", async ({ page }) => {
  await signIn(page, "Sam Save");
  await notebook(page, "notes");
  await page.keyboard.insertText("SELECT 1 AS one");
  await expect(page.locator(".nb-saved")).toHaveText("Saving…");
  await expect(page.locator(".nb-saved")).toHaveText("Saved");
  await add(page, "Python"); // the cursor is in the new cell
  await page.keyboard.insertText("precious = 42");
  await page.getByRole("link", { name: "Home" }).click(); // at once, before the automatic save
  await page.goto("/workspace");
  await page.locator(".tree").getByText("notes", { exact: true }).click();
  await expect(cell(page, 1)).toContainText("precious = 42");

  await cell(page, 1).getByLabel("Delete cell").click(); // asks first
  await page.getByRole("dialog").getByRole("button", { name: "Cancel" }).click();
  await expect(page.locator(".nb-cell")).toHaveCount(2);
  await cell(page, 1).getByLabel("Delete cell").click();
  await confirmDelete(page);
  await expect(page.locator(".nb-cell")).toHaveCount(1);
  await page.getByRole("button", { name: "Undo" }).click();
  await expect(cell(page, 1)).toContainText("precious = 42");
  await more(page, 1, "Duplicate");
  await expect(page.locator(".nb-cell")).toHaveCount(3);
  await language(page, 2, "Text");
  await expect(cell(page, 2).locator(".engine")).toHaveText("Text");

  // a file that was changed and then deleted does not come back
  await add(page, "SQL");
  await page.keyboard.insertText("SELECT 2");
  await page.locator(".toolbar").getByLabel("More actions").click();
  await page.getByRole("menuitem", { name: "Delete" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Delete" }).click();
  await expect(page.locator(".nb-cell")).toHaveCount(0);
  await page.waitForTimeout(2000);
  await page.reload();
  await expect(page.locator(".tree")).toBeVisible();
  await expect(page.locator(".tree").getByText("notes", { exact: true })).toHaveCount(0);
});

test("Shift+Enter goes on, and an error shows its line", async ({ page }) => {
  await signIn(page, "Lee Line");
  await notebook(page, "lines");
  await page.keyboard.insertText("SELECT 1 AS one,\nFROM WHERE");
  await page.keyboard.press("Shift+Enter");
  await expect(cell(page, 0).locator(".nb-out")).toContainText('near "WHERE"');
  await expect(cell(page, 0).locator(".error-line")).toHaveCount(1);
  await expect(page.locator(".nb-cell")).toHaveCount(2);
  await language(page, 1, "Python");
  await cell(page, 1).locator(".monaco-editor").click();
  await page.keyboard.insertText("a = 1\nb = 0\na / b");
  await page.keyboard.press("Control+Enter");
  await expect(cell(page, 1).locator(".nb-out")).toContainText("ZeroDivisionError");
  const mark = await cell(page, 1).locator(".error-line").boundingBox();
  const line = await cell(page, 1).locator(".view-line").nth(2).boundingBox();
  expect(Math.abs(mark!.y - line!.y)).toBeLessThan(3);

  await page.keyboard.insertText(" + 1"); // the mark goes as soon as the code changes
  await expect(cell(page, 1).locator(".error-line")).toHaveCount(0);
  await expect(cell(page, 1)).toContainText("changed since it ran");
});

test("the editor suggests tables, columns and results of other cells", async ({ page }) => {
  await signIn(page, "Tess Type");
  await runSql(page, "CREATE TABLE raw.parcels AS SELECT 1 AS parcel_id, 2.5 AS weight_kg");
  await notebook(page, "typing");
  await cell(page, 0).getByLabel("Result name").fill("heavy");
  await cell(page, 0).locator(".monaco-editor").click();
  await page.keyboard.type("SELECT * FROM raw.par");
  const suggestion = (name: string) => page.locator(".suggest-widget .monaco-list-row").filter({ hasText: name });
  await suggestion("raw.parcels").click();
  await expect(cell(page, 0)).toContainText("SELECT * FROM raw.parcels");
  await page.keyboard.type(" p WHERE p.");
  await expect(suggestion("weight_kg")).toBeVisible();
  await page.keyboard.type("wei");
  await suggestion("weight_kg").click();
  await page.keyboard.type(" > 1");
  await page.keyboard.press("Control+Enter");
  await expect(cell(page, 0).locator(".nb-out tbody tr")).toHaveCount(1);

  await add(page, "Python");
  await page.keyboard.type("hea");
  await expect(suggestion("heavy")).toBeVisible();
});

test("a selected cell listens to the keyboard; cells can be moved and hidden", async ({ page }) => {
  await signIn(page, "Kim Keys");
  await notebook(page, "keys");
  await page.keyboard.insertText("SELECT 1 AS first");
  await page.keyboard.press("Escape");
  await expect(cell(page, 0)).toBeFocused();
  await page.keyboard.press("b");
  await expect(cell(page, 1).locator(".monaco-editor.focused")).toBeVisible();
  await page.keyboard.insertText("SELECT 'd d' AS second"); // letters in the code are only letters
  await expect(page.locator(".nb-cell")).toHaveCount(2);
  await page.keyboard.press("Escape");
  await page.keyboard.press("ArrowUp");
  await expect(cell(page, 0)).toBeFocused();
  await page.keyboard.press("Control+Enter");
  await expect(cell(page, 0).locator(".nb-out tbody tr")).toHaveCount(1);

  await page.keyboard.press("d");
  await page.keyboard.press("d");
  await confirmDelete(page);
  await expect(page.locator(".nb-cell")).toHaveCount(1);
  await expect(cell(page, 0)).toBeFocused();
  await page.keyboard.press("Control+z");
  await expect(page.locator(".nb-cell")).toHaveCount(2);
  await expect(cell(page, 0)).toContainText("AS first");

  await cell(page, 0).locator(".grip").dragTo(cell(page, 1).locator(".nb-head"));
  await expect(cell(page, 1)).toContainText("AS first");
  await more(page, 1, "Hide code");
  await expect(cell(page, 1).locator(".monaco-editor")).toHaveCount(0);
  await cell(page, 1).getByRole("button", { name: "Code is hidden" }).click();
  await expect(cell(page, 1).locator(".monaco-editor")).toBeVisible();
});
