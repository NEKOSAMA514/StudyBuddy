import { test, expect } from "@playwright/test";
import { readFileSync } from "node:fs";
import { randomUUID } from "node:crypto";
import { join } from "node:path";

for (const kind of ["video", "document"]) {
  test(`${kind} 阅读中重新生成，保留正文直到手动切换新版`, async ({ page, request }) => {
    expect((await (await request.get("/__test__/identity")).json()).fake_services_used).toBe(true);
    expect((await request.put("/api/v1/settings/model", { data: { token: "fake-reader", stream: false } })).ok()).toBe(true);
    const video = kind === "video";
    const suffix = randomUUID();
    const root = `/api/v1/${kind}s`;
    const tasks = video ? "/api/v1/tasks" : "/api/v1/document-tasks";
    const file = video ? { name: suffix + ".mp4", mimeType: "video/mp4",
      buffer: Buffer.concat([readFileSync(join(process.env.E2E_MEDIA_DIR!, "sample-vp9.mp4")), Buffer.from(suffix)]) }
      : { name: suffix + ".txt", mimeType: "text/plain", buffer: Buffer.from("用于检查阅读中生成新版本。" + suffix) };
    const upload = await request.post(root, { multipart: { file } });
    expect(upload.status()).toBe(201);
    const { id } = await upload.json();
    try {
      const created = await request.post(`${root}/${id}/analyses`);
      expect(created.status()).toBe(202);
      const { task_id } = await created.json();
      await expect.poll(async () => (await (await request.get(`${tasks}/${task_id}`)).json()).status,
        { timeout: 20000 }).toBe("succeeded");
      await page.goto(`/#summary/${id}`);
      const paper = page.locator(".reader-paper .summary-section").first();
      await paper.evaluate(el => { el.dataset.retained = "yes"; });
      await page.getByRole("button", { name: "生成管理" }).click();
      const panel = page.locator(".reader-generation");
      await expect(panel.locator(".status-pill")).toHaveText("已完成");
      let hold = true;
      await page.route(`**${tasks}/*`, async route => {
        if (!hold) return route.continue();
        const response = await route.fetch();
        const current = await response.json();
        await route.fulfill({ response, json: { ...current, status: "running", stage: "planning", notes_state: "none",
          progress: { ...current.progress, percent: 40, current_step: 2, completed_steps: 1 } } });
      });
      await panel.getByRole("button", { name: "重新生成笔记" }).click();
      await page.getByRole("dialog").getByRole("button", { name: video ? "开始处理" : "开始生成", exact: true }).click();
      await expect(panel.getByRole("button", { name: "停止处理" })).toBeVisible();
      await expect(paper).toHaveAttribute("data-retained", "yes");
      await page.locator(".sidebar").screenshot({ path: test.info().outputPath("running.png") });
      await page.getByRole("button", { name: "章节目录" }).click();
      await page.getByRole("button", { name: /生成中 \d+%/ }).click();
      hold = false;
      await expect(panel.locator(".status-pill")).toHaveText("已完成", { timeout: 20000 });
      const choices = panel.locator(".generation-version");
      await expect(choices).toHaveCount(2);
      await expect(choices.last()).toHaveAttribute("aria-pressed", "true");
      await expect(paper).toHaveAttribute("data-retained", "yes");
      await page.locator(".sidebar").screenshot({ path: test.info().outputPath("done.png") });
      await page.setViewportSize({ width: 375, height: 750 });
      await page.getByRole("button", { name: "展开侧边栏" }).click();
      await expect(choices.first()).toBeInViewport();
      await page.locator(".sidebar").screenshot({ path: test.info().outputPath("mobile.png") });
      expect(await panel.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
      await choices.first().click();
      await expect(paper).toBeVisible();
      await expect(paper).not.toHaveAttribute("data-retained", "yes");
    } finally {
      await request.delete(`${root}/${id}`);
    }
  });
}
