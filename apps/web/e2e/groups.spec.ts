import { expect, test } from "@playwright/test";
import { runSql, signIn, signInAsAdmin } from "./helpers";

test("a table shared with a group is there for its members, until they leave", async ({ browser }) => {
  const admin = await (await browser.newContext()).newPage();
  const mai = await (await browser.newContext()).newPage();
  await signIn(mai, "Mai");
  await signInAsAdmin(admin);
  await runSql(admin, "CREATE TABLE main.default.targets AS SELECT 8123 AS goal");

  await admin.goto("/admin");
  await admin.getByPlaceholder("new group").fill("sales team");
  await admin.getByRole("button", { name: "Create group" }).click();
  await expect(admin.locator(".error-box")).toContainText("without spaces");
  await admin.getByPlaceholder("new group").fill("sales");
  await admin.getByRole("button", { name: "Create group" }).click();
  const box = admin.getByRole("dialog", { name: "Members of sales" });
  await box.getByLabel("new member").selectOption("mai");
  await box.getByRole("button", { name: "Add" }).click();
  await expect(box.getByRole("cell", { name: "mai" })).toBeVisible();
  await box.getByRole("button", { name: "Close" }).click();
  const row = admin.getByRole("row", { name: /^sales group mai/ });
  await expect(row).toBeVisible();

  for (const g of [
    "USE CATALOG ON CATALOG main",
    "USE SCHEMA ON SCHEMA main.default",
    "SELECT ON TABLE main.default.targets",
  ])
    await runSql(admin, `GRANT ${g} TO sales`);
  await runSql(mai, "SELECT * FROM main.default.targets");
  await expect(mai.getByRole("cell", { name: "8,123" }).or(mai.getByRole("cell", { name: "8123" }))).toBeVisible();

  await admin.goto("/admin");
  await row.getByRole("button", { name: "Change members" }).click();
  await box.getByRole("button", { name: "Remove" }).click();
  await admin.getByRole("button", { name: "Confirm" }).click(); // it asks first
  await expect(box).toContainText("Nobody yet");
  await runSql(mai, "SELECT * FROM main.default.targets");
  await expect(mai.locator(".error-box")).toBeVisible();
});
