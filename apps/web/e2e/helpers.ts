import { expect, Page } from "@playwright/test";

/** Sign in as a new user; every test uses its own people, so tests do not depend on each other. */
export async function signIn(page: Page, name: string) {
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
