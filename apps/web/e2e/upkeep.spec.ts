import { expect, test } from "@playwright/test";
import { addOldQueries, signIn, signInAsAdmin } from "./helpers";

test("a failed job is shown on Home and in the menu until its owner has looked", async ({ page }) => {
  await signIn(page, "Fay");
  await page.evaluate(async () => {
    const headers = { "Content-Type": "application/json", Authorization: `Bearer ${localStorage.getItem("lb_token")}` };
    const call = async (method: string, url: string, body?: unknown) => {
      const r = await fetch(url, { method, headers, body: body ? JSON.stringify(body) : undefined });
      if (!r.ok) throw new Error(`${url}: ${await r.text()}`);
      return r.json().catch(() => null);
    };
    const me = await call("GET", "/api/2.0/me");
    const path = `Users/${me.name}/broken.nb.py`;
    await call("PUT", "/api/2.0/workspace/file", { path, content: "# %%\nraise ValueError('no')\n" });
    const job = await call("POST", "/api/2.1/jobs", {
      name: "Nightly load",
      tasks: [{ task_key: "load", file_path: path }],
    });
    await call("POST", `/api/2.1/jobs/${job.id}/run-now`, {});
  });
  await page.goto("/");
  const box = page.getByRole("region", { name: "Needs your attention" });
  await expect(async () => {
    await page.reload();
    await expect(box).toContainText("Nightly load failed", { timeout: 1500 });
  }).toPass();
  await expect(page.locator(".nav-count")).toHaveText("1");
  await box.getByRole("link", { name: "Nightly load" }).click();
  await expect(page.locator(".nav-count")).toHaveCount(0);
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Recent notebooks" })).toBeVisible();
  await expect(box).toHaveCount(0);
});

test("clean-up deletes only what an admin ticks and approves", async ({ page }) => {
  await signInAsAdmin(page);
  addOldQueries(150);
  await page.goto("/admin?tab=Clean-up");
  await page.getByRole("button", { name: "Look now" }).click();
  const queries = page.getByRole("checkbox", { name: /150 queries/ });
  await expect(queries).not.toBeChecked();
  const approve = page.getByRole("button", { name: "Approve and delete…" });
  await expect(approve).toBeDisabled();

  await page.goto("/");
  await page.getByRole("link", { name: "Look at the list and decide" }).click();
  await queries.check();
  await approve.click();
  await page.getByRole("dialog").getByRole("button", { name: "Cancel" }).click();
  await page.reload();
  await queries.check(); // a No deletes nothing
  await approve.click();
  await expect(page.getByRole("dialog")).toContainText("150 old queries");
  await page.getByRole("dialog").getByRole("button").last().click();
  await expect(page.getByText(/Deleted: 0 runs, 150 queries/)).toBeVisible();
});

test("the address of the alert channel is never shown again", async ({ page }) => {
  await signInAsAdmin(page);
  await page.goto("/admin?tab=Alerts");
  const address = page.getByLabel("Webhook address");
  await address.fill("http://not-safe.example.com/x");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.locator(".error-box")).toContainText("https://");
  await address.fill("https://hooks.example.com/very-secret");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Alerts go to hooks.example.com")).toBeVisible();
  await expect(address).toHaveValue("");
  await page.getByRole("button", { name: "Stop sending" }).click();
  await expect(page.getByText("No channel is set.")).toBeVisible();
});
