import { test, expect, type APIRequestContext, type Locator, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { execFileSync } from "node:child_process";

const samplePath = process.env.E2E_VIDEO_PATH!;
if (!samplePath) throw new Error("请使用隔离浏览器服务并设置 E2E_VIDEO_PATH。");
const terminal = new Set(["succeeded", "failed", "paused", "interrupted"]);
function payload(name: string) {
  return { name, mimeType: "video/mp4", buffer: Buffer.concat([readFileSync(samplePath), Buffer.from(name)]) };
}
async function expectBadge(card: Locator, label: string, icon: "check" | "spinner" | "error" | "pause", tone: string) {
  const badge = card.getByRole("status").filter({ hasText: label });
  await expect(badge).toBeVisible();
  if (icon === "check") await expect(badge).toContainText("✓", { useInnerText: true });
  else {
    await expect(badge.locator(`[data-icon="${icon}"]`)).toBeVisible();
    await expect(badge).not.toContainText("✓", { useInnerText: true });
  }
  const expectedColor = await badge.evaluate((el, token) => {
    const probe = document.createElement("span");
    probe.style.color = "var(--" + token + ")";
    el.append(probe);
    const color = getComputedStyle(probe).color;
    probe.remove();
    return color;
  }, tone);
  await expect(badge).toHaveCSS("color", expectedColor);
}

async function save(request: APIRequestContext, name: string) {
  const file = payload(name);
  const response = await request.post("/api/v1/videos", { multipart: { file: { name, mimeType: file.mimeType, buffer: file.buffer } } });
  expect(response.status()).toBe(201);
  return response.json();
}
async function finish(request: APIRequestContext, id: string) {
  await expect.poll(async () => (await (await request.get(`/api/v1/tasks/${id}`)).json()).status, { timeout: 45000 }).toBe("succeeded");
}
async function drop(page: Page, files: { name: string; bytes: number[] }[]) {
  const transfer = await page.evaluateHandle(items => {
    const data = new DataTransfer();
    for (const item of items) data.items.add(new File([new Uint8Array(item.bytes)], item.name, { type: "video/mp4" }));
    return data;
  }, files);
  const zone = page.getByRole("region", { name: "文件上传", exact: true });
  await zone.dispatchEvent("dragenter", { dataTransfer: transfer });
  await expect(zone).toHaveClass(/dragging/);
  await zone.dispatchEvent("drop", { dataTransfer: transfer });
  await transfer.dispose();
}

test.beforeEach(async ({ request }) => {
  const identity = await request.get("/__test__/identity");
  expect(identity.ok(), "仅运行于隔离测试工厂").toBe(true);
  expect((await identity.json()).fake_services_used).toBe(true);
  for (const video of await (await request.get("/api/v1/videos")).json()) {
    if (video.latest_task && !terminal.has(video.latest_task.status)) {
      await request.post(`/api/v1/tasks/${video.latest_task.id}/stop`);
      await expect.poll(async () => terminal.has((await (await request.get(`/api/v1/tasks/${video.latest_task.id}`)).json()).status)).toBe(true);
    }
    expect((await request.delete(`/api/v1/videos/${video.id}`)).ok()).toBe(true);
  }
  expect((await request.put("/api/v1/settings/model", { data: { token: "fake-isolated-only", free_tier_confirmed: true } })).ok()).toBe(true);
});

test("主页及侧栏入口显示上传和文件列表，不恢复上次文件", async ({ page, request }) => {
  const video = await save(request, "历史文件.mp4");
  await page.addInitScript(id => localStorage.setItem("studybuddy-video", id), video.id);
  await page.goto("/#");
  await page.locator(".recents").getByRole("button", { name: "资料库" }).click();
  await expect(page).toHaveURL(/#summary$/);
  await expect(page.getByRole("heading", { name: "资料库", exact: true })).toBeVisible();
  const list = page.getByRole("region", { name: "文件列表", exact: true });
  await expect(list.getByText(video.filename, { exact: true })).toBeVisible();
  const titleCell = list.locator("tbody td").first();
  const titleWidth = await titleCell.evaluate(cell => cell.clientWidth / cell.closest("table")!.clientWidth);
  expect(titleWidth, "文件名和元数据应占表格的主要空间").toBeGreaterThan(0.5);
  expect(await titleCell.locator(".file-info").evaluate(info => info.scrollWidth <= info.clientWidth)).toBe(true);
  await expect(page.getByRole("region", { name: "文件上传", exact: true })).toBeVisible();
  await expect(page.locator(".player-panel")).toHaveCount(0);
  await list.getByRole("button", { name: video.filename, exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`#summary/${video.id}$`));
  await page.locator(".sidebar").getByRole("button", { name: "资料库", exact: true }).click();
  await expect(list).toBeVisible();
  await expect(page.locator(".player-panel")).toHaveCount(0);
  await page.screenshot({ path: test.info().outputPath("file-library.png"), fullPage: true });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test("工作台选择上传只生成卡片，取消不建任务，确认后才进入对应任务", async ({ page, request }) => {
  const writes: string[] = [];
  page.on("request", req => { if (req.method() === "POST") writes.push(new URL(req.url()).pathname); });
  await page.goto("/");
  const url = page.url();
  await expect(page.getByRole("region", { name: "文件上传" })).toContainText("视频最大 5 GB · 最长 5 小时");
  const chooser = page.waitForEvent("filechooser");
  await page.getByRole("button", { name: /上传文件.*选择文件/ }).focus();
  await page.keyboard.press("Enter");
  await (await chooser).setFiles(payload("本地课程录屏.mp4"));
  const card = page.getByRole("region", { name: "本地视频上传结果" });
  await expect(card.getByRole("heading")).toHaveText("本地课程录屏.mp4");
  await expectBadge(card, "已上传", "check", "success");
  await expect(card).toContainText("MP4");
  await expect(page).toHaveURL(url);
  await expect(page.locator(".player-panel")).toHaveCount(0);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.screenshot({ path: test.info().outputPath("local-video-workbench.png"), fullPage: true });
  const video = (await (await request.get("/api/v1/videos")).json())[0];
  expect(video.latest_task).toBeNull();
  const button = card.getByRole("button", { name: "生成笔记" });
  const preview = page.waitForRequest(req => req.url().includes(`/videos/${video.id}/analysis-preview?`));
  await button.click();
  const dialog = page.getByRole("dialog", { name: "生成笔记" });
  await expect(dialog).toContainText(video.filename);
  await preview;
  await expect(dialog.getByLabel("识别画面文字（OCR）")).toBeChecked();
  await page.screenshot({ path: test.info().outputPath("local-video-setup.png") });
  await dialog.getByRole("button", { name: "取消", exact: true }).click();
  await expect(page).toHaveURL(url);
  await page.reload();
  await expect(card).toBeVisible();
  expect(writes).toEqual(["/api/v1/videos"]);
  await button.click();
  await dialog.getByLabel("识别画面文字（OCR）").uncheck();
  const created = page.waitForResponse(res => res.request().method() === "POST" && res.url().endsWith("/analyses"));
  await dialog.getByRole("button", { name: "生成笔记", exact: true }).click();
  const response = await created;
  expect(response.request().postDataJSON().ocr_enabled).toBe(false);
  expect(writes).toEqual(["/api/v1/videos", `/api/v1/videos/${video.id}/analyses`]);
  await expect(page).toHaveURL(new RegExp(`#summary/${video.id}$`));
  await expect(page.getByText("这是自动化测试返回的总结：视频介绍 TCP 慢启动。", { exact: true })).toBeVisible({ timeout: 45000 });
});

test("资料库拖入本地视频留在原页，关闭卡片不删除文件，刷新不恢复已关闭的卡片", async ({ page }) => {
  await page.goto("/#summary");
  await page.setViewportSize({ width: 390, height: 844 });
  const file = payload("拖入文件.mp4");
  await drop(page, [{ name: file.name, bytes: [...file.buffer] }]);
  const card = page.getByRole("region", { name: "本地视频上传结果" });
  await expect(card.getByRole("heading")).toHaveText(file.name);
  await expect(page).toHaveURL(/#summary$/);
  expect(await card.evaluate(el => el.scrollWidth <= el.clientWidth && document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await card.getByRole("button", { name: "关闭任务卡片" }).click();
  await expect(card).toHaveCount(0);
  await page.reload();
  const row = page.getByRole("region", { name: "文件列表" }).getByRole("button", { name: file.name, exact: true });
  await expect(row).toBeVisible();
  await expect(card).toHaveCount(0);
  await row.click();
  await expect(page.locator(".player-panel h2")).toHaveText(file.name);
});

test("多个文件和不支持格式普通提示，不上传或生成错误报告", async ({ page }) => {
  const writes: string[] = [];
  page.on("request", req => { if (req.method() === "POST") writes.push(req.url()); });
  await page.goto("/#summary");
  const notice = page.getByRole("alert").filter({ hasText: /\S/ });
  await expect(notice).toBeHidden();
  await drop(page, [{ name: "one.mp4", bytes: [1] }, { name: "two.mp4", bytes: [2] }]);
  await expect(notice).toBeVisible();
  const multipleFiles = await notice.innerText();
  await drop(page, [{ name: "文档.zip", bytes: [1] }]);
  // 连续拖入时，前一次仍在屏幕上的提示不能算作第二次的反馈。
  await expect(notice).not.toHaveText(multipleFiles, { useInnerText: true });
  await expect(notice).toBeVisible();
  expect(writes).toHaveLength(0);
  await expect(page.getByRole("dialog")).toHaveCount(0);
});

test("上传等待响应时显示实际进度并阻止重复提交", async ({ page }) => {
  let release!: () => void;
  const waiting = new Promise<void>(resolve => { release = resolve; });
  const uploads: string[] = [];
  page.on("request", req => { if (req.method() === "POST" && /\/videos$/.test(req.url())) uploads.push(req.url()); });
  await page.route("**/api/v1/videos", async route => {
    if (route.request().method() === "POST") await waiting;
    await route.continue();
  });
  await page.goto("/#summary");
  await page.getByLabel("选择本地文件", { exact: true }).setInputFiles(payload("上传进度.mp4"));
  const progress = page.getByRole("progressbar", { name: "文件上传进度" });
  await expect(progress).toBeVisible();
  await expect.poll(() => uploads.length).toBe(1);
  await expect(page.locator(".file-upload-button")).toBeDisabled();
  await expect(page.getByLabel("选择本地文件", { exact: true })).toBeDisabled();
  const data = await page.evaluateHandle(() => {
    const transfer = new DataTransfer();
    transfer.items.add(new File(["ignored"], "second.mp4", { type: "video/mp4" }));
    return transfer;
  });
  await page.getByRole("region", { name: "文件上传", exact: true }).dispatchEvent("drop", { dataTransfer: data });
  expect(uploads).toHaveLength(1);
  release();
  await expect(page.getByRole("region", { name: "本地视频上传结果" })).toContainText("上传进度.mp4");
  await expect(page).toHaveURL(/#summary$/);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await data.dispose();
});

test("表格重命名和置顶保存后同步侧栏及详情", async ({ page, request }) => {
  const first = await save(request, "较早文件.mp4");
  await save(request, "最新文件.mp4");
  await page.goto("/#summary");
  const list = page.getByRole("region", { name: "文件列表", exact: true });
  await list.getByRole("button", { name: `管理文件：${first.filename}`, exact: true }).click();
  await page.getByRole("button", { name: "重命名", exact: true }).click();
  const rename = page.getByRole("dialog", { name: "重命名文件" });
  await rename.getByLabel("文件名称").fill("改名后的文件");
  await rename.getByRole("button", { name: "保存名称", exact: true }).click();
  await expect(rename).toHaveCount(0);
  await expect(page.locator(".sidebar").getByRole("button", { name: /改名后的文件/ }).first()).toBeVisible();
  await list.getByRole("button", { name: "管理文件：改名后的文件", exact: true }).click();
  await page.getByRole("button", { name: "置顶", exact: true }).click();
  await expect(list.locator("tbody tr").first()).toContainText("改名后的文件");
  await expect(list.locator("tbody tr").first()).toContainText("置顶");
  await page.reload();
  await expect(list.locator("tbody tr").first()).toContainText("改名后的文件");
  await list.getByRole("button", { name: "置顶改名后的文件", exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`#summary/${first.id}$`));
  await expect(page.locator(".player-panel h2")).toHaveText("改名后的文件");
});

test("上传失败留在入口，可重选同一文件重试", async ({ page }) => {
  let failed = false;
  await page.route("**/api/v1/videos", route => {
    if (route.request().method() === "POST" && !failed) {
      failed = true;
      return route.fulfill({ status: 400, json: { error: { code: "invalid_media", message: "测试上传失败", error_id: "upload-fixture-error" } } });
    }
    return route.continue();
  });
  await page.goto("/#summary");
  const input = page.getByLabel("选择本地文件", { exact: true });
  await expect(input).toHaveAttribute("accept", /\.mp4(?:,|$)/);
  await input.setInputFiles(payload("重试文件.mp4"));
  await expect(page.getByRole("alert").filter({ hasText: "测试上传失败" })).toBeVisible();
  await expect(page).toHaveURL(/#summary$/);
  await expect(page.getByRole("button", { name: /上传文件.*选择文件/ })).toBeEnabled();
  await page.getByLabel("选择本地文件", { exact: true }).setInputFiles(payload("重试文件.mp4"));
  await expect(page.getByRole("region", { name: "本地视频上传结果" })).toBeVisible();
  await expect(page).toHaveURL(/#summary$/);
  await expect(page.getByRole("dialog")).toHaveCount(0);
});

test("重复上传打开已有笔记，不自动再分析", async ({ page, request }) => {
  const video = await save(request, "重复文件.mp4");
  const task = await (await request.post(`/api/v1/videos/${video.id}/analyses`, { data: { ocr_enabled: false } })).json();
  await finish(request, task.task_id);
  const analyses: string[] = [];
  page.on("request", req => { if (req.method() === "POST" && /\/analyses$/.test(req.url())) analyses.push(req.url()); });
  await page.goto("/#summary");
  await page.getByLabel("选择本地文件", { exact: true }).setInputFiles(payload(video.filename));
  const card = page.getByRole("region", { name: "本地视频上传结果" });
  await expectBadge(card, "已有笔记", "check", "success");
  await card.getByRole("button", { name: "打开笔记", exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`#summary/${video.id}$`));
  await expect(page.getByText("这是自动化测试返回的总结：视频介绍 TCP 慢启动。", { exact: true })).toBeVisible();
  expect(analyses).toHaveLength(0);
  expect(await (await request.get("/api/v1/videos")).json()).toHaveLength(1);
});

test("关闭设置回到原详情或列表，删除当前文件不跳到另一份", async ({ page, request }) => {
  const first = await save(request, "保留文件.mp4");
  const second = await save(request, "删除文件.mp4");
  await page.goto(`/#summary/${second.id}`);
  await page.getByRole("link", { name: "设置", exact: true }).click();
  await page.getByRole("button", { name: "关闭设置", exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`#summary/${second.id}$`));
  await expect(page.locator(".player-panel h2")).toHaveText(second.filename);
  await page.getByRole("button", { name: "开始处理", exact: true }).click();
  await page.getByRole("dialog", { name: "生成笔记" }).getByRole("button", { name: "模型设置", exact: true }).click();
  await page.getByRole("button", { name: "关闭设置", exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`#summary/${second.id}$`));
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.locator(".sidebar").getByRole("button", { name: `管理文件：${second.filename}`, exact: true }).click();
  await page.getByRole("button", { name: "删除", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: /确认删除/ }).click();
  await expect(page).toHaveURL(/#summary$/);
  const list = page.getByRole("region", { name: "文件列表", exact: true });
  await expect(list.getByRole("button", { name: first.filename, exact: true })).toBeVisible();
  await expect(list.getByText(second.filename, { exact: true })).toHaveCount(0);
  await page.getByRole("link", { name: "设置", exact: true }).click();
  await page.getByRole("button", { name: "关闭设置", exact: true }).click();
  await expect(page).toHaveURL(/#summary$/);
});

test("返回列表保持后台处理，并自动刷新完成状态", async ({ page, request }) => {
  // 和上传端到端用例一样用 15 秒样本，保留 OCR 和完整后台流程。
  const sample = test.info().outputPath("background-processing.mp4");
  execFileSync("ffmpeg", ["-nostdin", "-v", "error", "-i", samplePath, "-t", "15", "-c", "copy", sample]);
  const saved = await request.post("/api/v1/videos", { multipart: { file: { name: "后台处理.mp4", mimeType: "video/mp4", buffer: readFileSync(sample) } } });
  expect(saved.status()).toBe(201);
  const video = await saved.json();
  const stops: string[] = [];
  page.on("request", req => { if (req.method() === "POST" && /\/stop$/.test(req.url())) stops.push(req.url()); });
  await page.goto(`/#summary/${video.id}`);
  await page.getByRole("button", { name: "开始处理", exact: true }).click();
  await page.getByRole("dialog", { name: "生成笔记" }).getByRole("button", { name: "生成笔记", exact: true }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.locator(".detail-back").click();
  const row = page.getByRole("region", { name: "文件列表", exact: true }).getByRole("row").filter({ has: page.getByTitle(video.filename, { exact: true }) });
  await expect(row.getByText(/处理中|排队中/)).toBeVisible();
  await expect(row.getByText("笔记已生成", { exact: true })).toBeVisible({ timeout: 45000 });
  expect(stops).toHaveLength(0);
});

test("文件列表展示超过 100 条及各种状态，行菜单不进入详情", async ({ page }) => {
  const states = [null, "queued", "running", "succeeded", "failed", "paused", "interrupted", "stopping"];
  const files = Array.from({ length: 105 }, (_, index) => ({ id: `item-${index}`, filename: `资料-${index}.mp4`, size_bytes: 2000,
    created_at: "2026-10-11T00:00:00+00:00", latest_task: states[index % states.length] ? { status: states[index % states.length] } : null }));
  const documents = [true, false].map(extracted => ({ id: `document-${extracted}`, kind: "document", format: "pdf", extracted,
    filename: extracted ? "提取完成.pdf" : "等待提取.pdf", size_bytes: 2000, created_at: "2026-10-11T00:00:00+00:00" }));
  await page.route("**/api/v1/videos", route => route.request().method() === "GET" ? route.fulfill({ json: files }) : route.continue());
  await page.route("**/api/v1/documents", route => route.fulfill({ json: documents }));
  await page.goto("/#summary");
  const list = page.getByRole("region", { name: "文件列表", exact: true });
  await expect(list.getByRole("row")).toHaveCount(files.length + documents.length + 1);
  for (const status of ["未生成笔记", "排队中", "处理中", "笔记已生成", "处理失败", "已停止", "已中断", "正在停止"])
    await expect(list.getByText(status, { exact: true }).first()).toBeVisible();
  for (const { filename, extracted } of documents) {
    const status = extracted ? "已提取" : "待处理";
    await expect(list.getByRole("row").filter({ hasText: filename }).locator(".status-pill")).toHaveText(status);
    await expect(page.locator(".sidebar .library-item").filter({ hasText: filename }).locator("small")).toHaveText(`PDF · ${status}`);
  }
  const filters = list.getByRole("group", { name: "筛选资料" });
  for (const [label, count] of [["文档", 2], ["视频", 105], ["待生成", 16], ["任务", 78], ["全部", 107]] as const) {
    const filter = filters.getByRole("button", { name: label, exact: true });
    await filter.click();
    await expect(filter).toHaveAttribute("aria-pressed", "true");
    await expect(list.locator("tbody tr")).toHaveCount(count);
    await expect(list.getByRole("status")).toHaveText(`${count} 份`);
  }
  await page.setViewportSize({ width: 375, height: 812 });
  await expect(list.getByRole("button", { name: "资料-0.mp4", exact: true })).toBeVisible();
  await list.getByRole("button", { name: "管理文件：资料-0.mp4", exact: true }).click();
  await expect(page.getByRole("button", { name: "重命名", exact: true })).toBeVisible();
  await expect(page).toHaveURL(/#summary$/);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test("不存在的详情地址提供返回入口，不自动选择其他文件", async ({ page, request }) => {
  await save(request, "真实文件.mp4");
  await page.goto("/#summary/missing-file");
  await expect(page.getByText("文件不存在或已被删除。", { exact: true })).toBeVisible();
  await expect(page.locator(".player-panel")).toHaveCount(0);
  await page.locator(".notice").getByRole("button", { name: "返回", exact: true }).click();
  await expect(page.getByRole("region", { name: "文件列表", exact: true })).toBeVisible();
});

test("失败重做保留旧笔记入口；进度与详情按任务状态区分", async ({ page, request }) => {
  const video = await save(request, "已有版本.mp4");
  const created = await (await request.post(`/api/v1/videos/${video.id}/analyses`, { data: { ocr_enabled: false } })).json();
  await finish(request, created.task_id);
  const item = (await (await request.get("/api/v1/videos")).json())[0];
  expect(item.saved_note_id).toBe(created.task_id);
  let status = "failed";
  const current = () => ({ ...item.latest_task, id: "later-attempt", status, stage: "checking", notes_state: "none", notes_revision: 0 });
  await page.route("**/api/v1/videos", route => route.fulfill({ json: [{ ...item, latest_task: current() }] }));
  await page.route("**/api/v1/tasks/later-attempt", route => route.fulfill({ json: current() }));
  await page.goto("/");
  await page.evaluate(id => sessionStorage.setItem("studybuddy-upload-result", id), video.id);
  await page.reload();
  const card = page.getByRole("region", { name: "本地视频上传结果" });
  await expectBadge(card, "生成失败", "error", "danger");
  await card.getByRole("button", { name: "打开已有笔记" }).click();
  await expect(page.getByText("这是自动化测试返回的总结：视频介绍 TCP 慢启动。", { exact: true })).toBeVisible();
  await page.goBack();
  await card.getByRole("button", { name: "查看详情" }).click();
  await expect(page.locator(".video-column .task-panel")).toBeVisible();
  await page.goBack();
  await card.getByRole("button", { name: "重新生成", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "重新生成笔记" })).toBeVisible();
  await page.getByRole("button", { name: "取消", exact: true }).click();
  status = "paused";
  await page.reload();
  await expectBadge(card, "已停止", "pause", "warning");
  await expect(card.getByRole("button", { name: "重新生成" })).toBeEnabled();
  status = "interrupted";
  await page.reload();
  await expectBadge(card, "已中断", "pause", "warning");
  status = "running";
  await page.reload();
  await expectBadge(card, "生成中", "spinner", "info");
  await expect(card.getByRole("button", { name: "重新生成" })).toHaveCount(0);
  await card.getByRole("button", { name: "查看进度" }).click();
  await expect(page.locator(".video-column .task-panel")).toBeVisible();
});

test("工作台双卡明暗主题和四种宽度", async ({ page }) => {
  const title = "数据结构与算法：散列表的冲突处理、查找与性能比较";
  const metadata = { title, url: "https://www.youtube.com/watch?v=fixture", thumbnail: "/__test__/unavailable-cover", duration: 5025,
    source: { platform: "youtube" }, qualities: [1080], default_quality: 1080, quality_options: [{ height: 1080, ext: "mp4", filesize: 328 * 1024 ** 2, approximate: false }] };
  const task = { id: "visual-fixture", url: metadata.url, metadata, quality: 1080, status: "running", stage: "downloading", progress: 68.4, error: null };
  await page.route("**/__test__/unavailable-cover", route => route.fulfill({ status: 404, body: "" }));
  await page.route("**/api/v1/video-downloads/parse", route => route.fulfill({ json: metadata }));
  await page.route("**/api/v1/video-downloads", route => route.fulfill({ json: task }));
  await page.route("**/api/v1/video-downloads/visual-fixture", route => route.fulfill({ json: task }));
  await page.goto("/");
  await page.getByLabel("选择本地文件").setInputFiles(payload("操作系统课程录屏：进程与线程.mp4"));
  const local = page.getByRole("region", { name: "本地视频上传结果" });
  const online = page.getByRole("region", { name: "视频下载结果" });
  await expect(local).toBeVisible();
  await page.getByLabel("视频链接", { exact: true }).fill(metadata.url);
  await page.getByRole("button", { name: "解析链接" }).click();
  await online.getByRole("button", { name: "下载视频" }).click();
  await expect(online).toContainText("01:23:45");
  await expect(online.getByRole("progressbar")).toHaveAttribute("value", "68.4");
  await expect(online.locator(".file-cover:not(.image-cover)")).toBeVisible();
  const widths = test.info().project.name === "desktop-887" ? [320, 887] : [390, 1280];
  for (const width of widths) {
    await page.setViewportSize({ width, height: width < 700 ? 844 : 900 });
    for (const theme of ["light", "dark"]) {
      if (await page.locator("html").getAttribute("data-theme") !== theme) {
        const toggle = page.locator(".theme-toggle");
        if (await toggle.isVisible()) await toggle.click();
        else {
          await page.getByRole("button", { name: /^显示主题/ }).click();
          await page.getByRole("button", { name: theme === "dark" ? "夜读" : "暖纸", exact: true }).click();
        }
      }
      await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
      await expect(online.getByRole("heading")).toHaveAttribute("title", title);
      for (const card of [local, online]) expect(await card.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
      const lc = (await local.locator(".file-cover").boundingBox())!;
      const dc = (await online.locator(".file-cover").boundingBox())!;
      expect(dc.width / dc.height).toBeCloseTo(16 / 9, 1);
      expect(lc.width / lc.height).toBeCloseTo(16 / 9, 1);
      expect(dc.width).toBeGreaterThanOrEqual(width < 700 ? 88 : 160);
      expect(dc.width).toBeLessThanOrEqual(width < 700 ? 124 : 200);
      await expect(online.locator(".file-cover")).toHaveText("MP4");
      await expect(online.locator(".file-cover [data-icon=film]")).toBeVisible();
      await page.evaluate(() => window.scrollTo(0, 0));
      if (width < 700) {
        const bar = online.getByRole("progressbar");
        const top = page.getByRole("button", { name: "回到顶端" });
        const bb = (await bar.boundingBox())!;
        const tb = (await top.boundingBox())!;
        expect(bb.x + bb.width).toBeLessThan(tb.x - 4);
        expect(await page.locator(".bv-label").evaluate(el => el.getClientRects().length)).toBe(1);
        // Align the floating button with the bar vertically rather than testing only a lucky scroll position.
        await page.setViewportSize({ width, height: Math.min(844, Math.round(bb.y + bb.height / 2 + 41)) });
        await bar.evaluate(el => {
          const center = (node: Element) => { const r = node.getBoundingClientRect(); return r.top + r.height / 2; };
          window.scrollBy({ top: center(el) - center(document.querySelector(".back-to-top")!), behavior: "instant" });
        });
        const alignedBar = (await bar.boundingBox())!;
        const alignedButton = (await top.boundingBox())!;
        expect(Math.abs(alignedBar.y + alignedBar.height / 2 - alignedButton.y - alignedButton.height / 2)).toBeLessThan(2);
        expect(await bar.evaluate(el => {
          const r = el.getBoundingClientRect();
          return document.elementFromPoint(r.right - 2, r.top + r.height / 2) === el;
        })).toBe(true);
        await page.screenshot({ path: test.info().outputPath(`progress-clear-${theme}-${width}.png`), animations: "disabled" });
        await page.setViewportSize({ width, height: 844 });
        await page.evaluate(() => window.scrollTo({ top: 0, behavior: "instant" }));
        const percent = online.locator(".video-download-status small");
        expect(await percent.evaluate(el => {
          const box = el.getBoundingClientRect();
          const hit = document.elementFromPoint(box.left + 8, box.top + box.height / 2);
          return hit === el || el.contains(hit);
        })).toBe(true);
      }
      await page.screenshot({ path: test.info().outputPath(`workspace-${theme}-${width}.png`), fullPage: true, animations: "disabled" });
    }
  }
});
