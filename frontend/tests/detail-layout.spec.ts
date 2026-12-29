import { test, expect, type APIRequestContext } from "@playwright/test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const payload = (name: string, samplePath = process.env.E2E_VIDEO_PATH!) => ({ name, mimeType: "video/mp4", buffer: Buffer.concat([readFileSync(samplePath), Buffer.from(name)]) });
async function save(request: APIRequestContext, name: string, samplePath?: string) {
  const response = await request.post("/api/v1/videos", { multipart: { file: payload(name, samplePath) } });
  expect(response.status()).toBe(201);
  return response.json();
}

test.beforeAll(async ({ request }) => {
  expect((await (await request.get("/__test__/identity")).json()).fake_services_used).toBe(true);
  await request.put("/api/v1/settings/model", { data: { token: "fake-layout-only" } });
});

test("详情保留重新选择文件，取消不影响笔记，选新文件仅保存", async ({ page, request }) => {
  // 预置已完成的笔记只需短片，避免长样片在模拟 OCR 延时上耗尽等待时间。
  const video = await save(request, `原文件-${Date.now()}.mp4`, join(process.env.E2E_MEDIA_DIR!, "sample-vp9.mp4"));
  const { task_id } = await (await request.post(`/api/v1/videos/${video.id}/analyses`)).json();
  await expect.poll(async () => (await (await request.get(`/api/v1/tasks/${task_id}`)).json()).status, { timeout: 45000 }).toBe("succeeded");
  const analyses: string[] = [];
  page.on("request", request => { if (request.method() === "POST" && /\/analyses$/.test(request.url())) analyses.push(request.url()); });
  await page.goto(`/#summary/${video.id}`);
  await expect(page.locator(".player-panel .player-actions")).toHaveCount(0);
  await page.getByRole("button", { name: "版本与导出" }).click();
  await page.getByRole("button", { name: "回到生成" }).click();
  const reselect = page.getByRole("button", { name: "重新选择文件", exact: true });
  await expect(reselect).toBeVisible();
  await expect(page.getByRole("button", { name: "回到笔记 ↓", exact: true })).toBeVisible();
  let chooser = page.waitForEvent("filechooser");
  await reselect.click();
  await (await chooser).setFiles([]);
  const originalNote = page.getByText("这是自动化测试返回的总结：视频介绍 TCP 慢启动。", { exact: true });
  await expect(originalNote).toBeVisible();
  const notice = page.getByRole("alert").filter({ hasText: /\S/ });
  await expect(notice).toBeHidden();
  chooser = page.waitForEvent("filechooser");
  await reselect.click();
  await (await chooser).setFiles({ name: "程序.exe", mimeType: "application/octet-stream", buffer: Buffer.from("executable") });
  await expect(notice).toBeVisible();
  await expect(page).toHaveURL(new RegExp(`#summary/${video.id}$`));
  await expect(originalNote).toBeVisible();
  chooser = page.waitForEvent("filechooser");
  await reselect.click();
  const next = payload(`新文件-${Date.now()}.mp4`);
  await (await chooser).setFiles(next);
  // 保存回执不等于已打开详情；从资料入口重新进入，核对保存的是这份新文件且没有启动生成。
  await page.getByRole("link", { name: next.name }).click();
  await expect(page.getByRole("heading", { name: next.name, exact: true })).toBeVisible();
  const stored = await (await request.get("/api/v1/videos")).json();
  expect(stored.find((item: { filename: string }) => item.filename === next.name)).toMatchObject({ latest_task: null });
  await expect(originalNote).toBeHidden();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(reselect).toBeVisible();
  expect(analyses).toHaveLength(0);
});

test("文件页和播放器随工作区伸展，宽窄窗口无固定宽度限制", async ({ page, request }) => {
  const video = await save(request, `布局-${Date.now()}.mp4`);
  for (const width of [1920, 1280, 887, 537, 531]) {
    await page.setViewportSize({ width, height: 871 });
    await page.goto(`/#summary/${video.id}`);
    await expect(page.locator(".player-panel h2")).toHaveText(video.filename);
    const bounds = await page.locator("main").evaluate(main => {
      const box = main.getBoundingClientRect();
      const style = getComputedStyle(main);
      const player = main.querySelector(".player-panel")!.getBoundingClientRect();
      const task = main.querySelector(".task-panel")!.getBoundingClientRect();
      return { available: box.width - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight), playerWidth: player.width, playerBottom: player.bottom, taskTop: task.top };
    });
    expect(Math.abs(bounds.playerWidth - bounds.available)).toBeLessThan(1);
    expect(bounds.taskTop).toBeGreaterThan(bounds.playerBottom);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: test.info().outputPath(`detail-${width}.png`), fullPage: false });
    await page.locator(".detail-back").click();
    await expect(page.locator(".file-upload")).toBeVisible();
    const gap = await page.locator("main").evaluate(main => {
      const style = getComputedStyle(main);
      return main.getBoundingClientRect().width - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight) - main.querySelector(".file-library")!.getBoundingClientRect().width;
    });
    expect(Math.abs(gap)).toBeLessThan(1);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: test.info().outputPath(`files-${width}.png`), fullPage: false });
  }
});
