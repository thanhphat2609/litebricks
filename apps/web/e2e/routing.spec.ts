import { expect, test } from "@playwright/test";
import { signInAsAdmin, startWorker } from "./helpers";

test("an admin sees which machine took which task", async ({ page }) => {
  test.setTimeout(120_000); // a slow computer needs a while for 13 tasks
  await signInAsAdmin(page);
  const stop = await startWorker("vm-two");
  try {
    const run = await page.evaluate(async () => {
      const headers = {
        "Content-Type": "application/json",
        Authorization: `Bearer ${localStorage.getItem("lb_token")}`,
      };
      const call = async (method: string, url: string, body?: unknown) => {
        const r = await fetch(url, { method, headers, body: body ? JSON.stringify(body) : undefined });
        if (!r.ok) throw new Error(`${url}: ${await r.text()}`);
        return r.json().catch(() => null);
      };
      const file = async (name: string, content: string) => {
        const path = `Users/admin/routing/${name}.nb.py`;
        await call("PUT", "/api/2.0/workspace/file", { path, content });
        return path;
      };
      const nap = await file("nap", "# %%\nimport time\ntime.sleep(3)\n");
      const bad = await file("bad", "# %%\nraise ValueError('no')\n");
      const naps = Array.from({ length: 12 }, (_, i) => ({ task_key: `nap_${i}`, file_path: nap }));
      const tasks = [
        ...naps,
        { task_key: "bad", file_path: bad },
        { task_key: "after_bad", file_path: nap, depends_on: ["bad"] },
      ];
      const job = await call("POST", "/api/2.1/jobs", { name: "Many naps", tasks });
      return (await call("POST", `/api/2.1/jobs/${job.id}/run-now`, {})).id;
    });
    await page.goto(`/admin?tab=Routing&run=${run}`);
    const now = page.getByRole("group", { name: "Master, queues and machines" });
    await expect(now.locator(".dag-node", { hasText: "vm-two" })).toContainText(/[12] of 2 places busy/);
    await expect(now.locator(".dag-node", { hasText: "queue etl" })).toContainText("waiting");

    const route = page.getByRole("table", { name: "The route of each task" });
    await expect(route.getByRole("row", { name: /^bad / })).toContainText(/taken by .* failed after/, {
      timeout: 40_000, // 12 naps may go first
    });
    await expect(route.getByRole("row", { name: /^after_bad / })).toContainText("no worker took it");
    await expect(page.locator(".routed-runs button[aria-pressed=true]")).toContainText("FAILED", { timeout: 40_000 });

    const bars = page.locator(".timeline-host").filter({ hasText: "vm-two" }).locator(".bar");
    expect(await bars.count()).toBeGreaterThan(1);
    await expect(page.locator(".timeline .bar")).toHaveCount(13);
    const name = (await bars.first().textContent())!;
    await bars.first().click();
    await expect(route.locator("tr.sel")).toHaveCount(1);
    await expect(route.locator("tr.sel td").first()).toHaveText(name);

    const share = page.getByRole("table", { name: "Tasks per machine" }).getByRole("row", { name: /vm-two/ });
    await expect(share).toContainText(/etl \d+/);
  } finally {
    stop();
  }
  const row = page.getByRole("table", { name: "Tasks per machine" }).getByRole("row", { name: /vm-two/ });
  await expect(row).toContainText("not running now");
});
