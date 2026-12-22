import { expect, test } from "@playwright/test";
import { signIn } from "./helpers";

test("home: start a notebook, find it again, and keep it open after a reload", async ({ page }) => {
  await signIn(page, "Hana Home");
  await expect(page.locator("h1")).toHaveText("Hello, Hana Home");
  await page.getByRole("button", { name: /New notebook/ }).click();
  await page.getByPlaceholder("load_orders").fill("my_first");
  await page.getByRole("button", { name: "OK", exact: true }).click();
  await expect(page.locator(".nb-title")).toHaveText("my_first");
  await page.reload();
  await expect(page.locator(".nb-title")).toHaveText("my_first");

  await page.getByRole("link", { name: "Home" }).click();
  await page.getByRole("link", { name: "my_first" }).click();
  await expect(page.locator(".nb-title")).toHaveText("my_first");
  await page.getByRole("button", { name: "More actions" }).click();
  await page.getByRole("menuitem", { name: "Delete" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Delete" }).click();
  await expect(page.locator(".nb-title")).toHaveCount(0);
});

test("the sign-in page does not load the code editor", async ({ page }) => {
  const files: string[] = [];
  page.on("request", (r) => files.push(r.url()));
  await page.goto("/");
  await expect(page.getByLabel("email")).toBeVisible();
  expect(files.filter((f) => f.includes("CodeEditor"))).toEqual([]);
});

test("on a phone the menu opens and closes, and pages fit the screen", async ({ browser }) => {
  const page = await (await browser.newContext({ viewport: { width: 390, height: 844 } })).newPage();
  await page.goto("/");
  await page.getByLabel("email").fill("phoebe@gmail.com");
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByLabel("your name").fill("Phoebe");
  await page.getByRole("button", { name: "Continue" }).click();
  const menu = page.getByRole("navigation", { name: "Main" });
  await expect(page.locator("h1")).toBeVisible();
  await expect(menu).toBeHidden();
  for (const [link, path] of [
    ["Jobs", "/jobs"],
    ["Catalog", "/catalog"],
    ["Compute", "/compute"],
    ["Workspace", "/workspace"],
  ]) {
    await page.getByRole("button", { name: "Menu" }).click();
    await menu.getByRole("link", { name: link }).click();
    await expect(page).toHaveURL(new RegExp(path));
    await expect(menu).toBeHidden();
    const extra = await page.locator("main").evaluate((m) => m.scrollWidth - m.clientWidth);
    expect(extra, `${path} is wider than the screen`).toBeLessThanOrEqual(1);
  }
});

test("Google Sign-In: back from Google, a new person says their name", async ({ page }) => {
  // the server's side has its own tests (test_google.py); here it is played by the test
  await page.route("**/api/2.0/auth/config", (r) => r.fulfill({ json: { mode: "google" } }));
  await page.route("**/api/2.0/auth/google", (r) =>
    r.request().postDataJSON().name === "Lan"
      ? r.fulfill({ status: 409, json: { error_code: "NAME_TAKEN", message: "The name 'Lan' is already used" } })
      : r.fulfill({ json: { status: "NEEDS_NAME", suggested_name: "Lan" } }),
  );
  await page.goto("/#error=This+sign-in+is+too+old");
  await expect(page.getByText("This sign-in is too old")).toBeVisible();
  await expect(page.getByRole("button", { name: "Sign in with Google" })).toBeVisible();
  await page.goto("about:blank");
  await page.goto("/#google");
  await expect(page.getByLabel("your name")).toHaveValue("Lan");
  expect(new URL(page.url()).hash).toBe("");
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByText("already used")).toBeVisible();
});
