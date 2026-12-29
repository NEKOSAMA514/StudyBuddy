import { test as base, expect, type APIRequestContext } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";

const test = base.extend<{ owned: Set<string> }>({
  owned: async ({}, use) => { await use(new Set<string>()); },
});

async function isolated(request: APIRequestContext) {
  const response = await request.get("/__test__/identity", { maxRedirects: 0 });
  expect(response.ok(), "No writable isolated test service").toBe(true);
  expect((await response.json()).fake_services_used).toBe(true);
}

async function write(request: APIRequestContext, method: "post" | "put" | "patch" | "delete",
                     url: string, options?: Parameters<APIRequestContext["post"]>[1]) {
  await isolated(request);
  return request[method](url, { ...options, maxRedirects: 0 });
}

async function upload(request: APIRequestContext, owned: Set<string>, name: string, sample: string | Buffer) {
  const id = randomUUID();
  const filename = name.replace(/(\.[^.]+)$/, `-${id}$1`);
  const buffer = typeof sample === "string" ? Buffer.from(`${sample}\n${id}`) : sample;
  const response = await write(request, "post", "/api/v1/documents", { multipart: {
    file: { name: filename, mimeType: "application/octet-stream", buffer },
  } });
  expect(response.ok()).toBe(true);
  const doc = await response.json();
  expect(doc.reused).toBe(false);
  expect(doc.filename).toBe(filename);
  expect(typeof doc.id).toBe("string");
  expect(doc.id).not.toBe("");
  owned.add(doc.id);
  return doc;
}

test.beforeEach(async ({ request, context, baseURL }) => {
  const origin = new URL(baseURL!).origin;
  await context.route("**/*", async route => {
    if (["GET", "HEAD", "OPTIONS"].includes(route.request().method())) return route.fallback();
    if (new URL(route.request().url()).origin !== origin) return route.abort();
    try { await isolated(request); } catch { return route.abort(); }
    return route.fallback();
  });
  await write(request, "put", "/api/v1/settings/model", { data: { token: "fake-document-browser", stream: false } });
});

test.afterEach(async ({ request, owned }) => {
  await isolated(request);
  for (const id of owned) {
    const docs = await (await request.get("/api/v1/documents")).json();
    const task = docs.find((row: { id: string }) => row.id === id)?.latest_task;
    if (task && ["queued", "running", "stopping"].includes(task.status)) {
      await write(request, "post", `/api/v1/document-tasks/${task.id}/stop`);
      await expect.poll(async () => (await (await request.get(`/api/v1/document-tasks/${task.id}`)).json()).status)
        .not.toMatch(/^(queued|running|stopping)$/);
    }
    expect((await write(request, "delete", `/api/v1/documents/${id}`)).ok()).toBe(true);
  }
});

test("文档切换 API 按全局预算重新预检，超过八段仍可生成", async ({ page, request, owned }) => {
  const doc = await upload(request, owned, "预算预检.txt", "原文".repeat(6500));
  const created = await write(request, "post", "/api/v1/settings/model/profiles", { data: {
    name: "另一文档连接", token: "fake-preview",
  } });
  expect(created.ok()).toBe(true);
  const { active_id: originalProfile, profiles } = await created.json();
  const profile = profiles.at(-1).id;
  const pattern = `**/documents/${doc.id}/analysis-preview?llm_profile_id=${profile}&note_style=*`;
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route(pattern, async route => {
    const response = await route.fetch();
    await held;
    await route.fulfill({ response }).catch(() => {});
  });
  await page.goto(`/#summary/${doc.id}`);
  await expect(page.locator("#document-generation .panel-header h2")).toHaveText("处理进度");
  await expect(page.locator("#document-generation .panel-header .status-pill")).toHaveText("待开始");
  await expect(page.locator("#document-generation").getByRole("progressbar")).toHaveCount(0);
  await page.getByRole("button", { name: "生成笔记", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: /^(重新)?生成笔记$/ });
  const start = dialog.getByRole("button", { name: "生成笔记", exact: true });
  const picker = dialog.getByRole("combobox", { name: "API 配置" });
  await expect(dialog.getByText(/预计 1 段/)).toBeVisible();
  await picker.selectOption(profile);
  await expect(start).toBeDisabled();
  await expect(dialog.getByRole("status")).toContainText("正在检查所选配置");
  await picker.selectOption(originalProfile);
  release();
  await expect(start).toBeEnabled();
  await expect(dialog.getByText(/预计 1 段/)).toBeVisible();
  await page.unroute(pattern);
  const stylePath = "/api/v1/settings/note-style";
  const original = await (await request.get(stylePath)).json();
  try {
    expect((await write(request, "put", stylePath, { data: { ...original, input_text_limit: 6000 } })).ok()).toBe(true);
    await picker.selectOption(profile);
    await expect(dialog.getByText(/预计 (?:9|[1-9]\d+) 段/)).toBeVisible();
    await expect(start).toBeEnabled();
    const originalPreview = page.waitForResponse(r => r.url().includes(`/documents/${doc.id}/analysis-preview?`)
      && new URL(r.url()).searchParams.get("llm_profile_id") === originalProfile);
    await picker.selectOption(originalProfile);
    await originalPreview;
    await expect(dialog.getByText(/预计 (?:9|[1-9]\d+) 段/)).toBeVisible();
    await dialog.getByRole("button", { name: "取消", exact: true }).click();
  } finally {
    await write(request, "put", stylePath, { data: original });
  }
});

test("文档笔记复用清单与脚注修复，窄屏保留章节层级", async ({ page, request, owned }) => {
  const doc = await upload(request, owned, "正文结构.txt", "概念讲解与相关依据。");
  const created = await write(request, "post", `/api/v1/documents/${doc.id}/analyses`, { data: {} });
  expect(created.ok()).toBe(true);
  const { task_id: taskId } = await created.json();
  await expect.poll(async () => (await (await request.get(`/api/v1/document-tasks/${taskId}`)).json()).status).toBe("succeeded");
  await page.route(`**/api/v1/document-analyses/${taskId}`, async route => {
    const response = await route.fetch();
    const result = await response.json();
    const chapter = result.chapters[0];
    result.chapters = [1, 2].map(i => ({ ...chapter, chapter_id: `C${i}`, title: `第${i}章`,
      markdown: `## 条件说明\n\n- [x] 已验证\n- [ ] 待复习\n\n结论[^1]。\n\n[^1]: 第${i}章原文依据。` }));
    await route.fulfill({ response, json: result });
  });
  await page.setViewportSize({ width: 375, height: 871 });
  await page.goto(`/#summary/${doc.id}`);
  await expect(page.locator("#document-notes .overview .eyebrow")).toHaveText("材料导览");
  const bodies = page.locator("#document-notes .summary-section .note-markdown");
  await expect(bodies).toHaveCount(2);
  const body = bodies.first();
  await expect(body.getByRole("checkbox", { name: "已完成", exact: true })).toBeChecked();
  await expect(body.getByRole("checkbox", { name: "未完成", exact: true })).not.toBeChecked();
  for (const [index, chapter] of (await bodies.all()).entries()) {
    const ref = chapter.locator("a[data-footnote-ref]");
    await ref.click();
    const definition = chapter.locator("section[data-footnotes] li");
    await expect(definition).toBeFocused();
    await expect(definition).toContainText(`第${index + 1}章原文依据`);
    await definition.locator("a[data-footnote-backref]").click();
    await expect(ref).toBeFocused();
  }
  const chapter = page.locator("#document-notes .summary-section > .note-heading > h3").first();
  expect(await chapter.evaluate(element => Number.parseFloat(getComputedStyle(element).fontSize)))
    .toBeGreaterThan(await body.locator("h2").first().evaluate(element => Number.parseFloat(getComputedStyle(element).fontSize)));
  expect(page.url()).toContain(`/#summary/${doc.id}`);
});

for (const extension of ["pdf", "docx", "ppt", "pptx", "xlsx", "csv", "txt", "md"]) {
  test(`${extension}文档生成和双格式下载无需识别模型`, async ({ page, request, owned }) => {
    const sample = await request.get(`/__test__/document-samples/${extension}?unique=true`);
    const doc = await upload(request, owned, `笔记样本.${extension}`, await sample.body());
    const recognizers: string[] = [];
    const sourceRequests: string[] = [];
    page.on("request", request => { if (request.url().includes("/settings/recognition")) recognizers.push(request.url()); });
    page.on("request", request => { if (new URL(request.url()).pathname === `/api/v1/documents/${doc.id}/sources`) sourceRequests.push(request.url()); });
    await page.goto(`/#summary/${doc.id}`);
    await page.getByRole("button", { name: "生成笔记", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: /^(重新)?生成笔记$/ });
    await expect(dialog.getByText(/预计 \d+ 段/)).toBeVisible();
    await expect(dialog.getByRole("combobox", { name: "API 配置" })).toBeVisible();
    await expect(dialog.getByText("语音识别模型", { exact: true })).toHaveCount(0);
    await dialog.getByRole("button", { name: "生成笔记", exact: true }).click();
    const notes = page.locator("#document-notes");
    await expect(notes.getByRole("heading", { name: "文档主题总结", exact: true })).toBeVisible({ timeout: 15000 });
    await expect(notes.locator(".summary-section")).not.toHaveCount(0);
    await expect(notes.locator(".note-markdown strong").first()).toHaveText("主要结论");
    await expect(page.locator(".reader-toolbar")).toBeVisible();
    expect(recognizers).toHaveLength(0);
    for (const label of ["下载 TXT", "下载 Markdown"]) {
      const pending = page.waitForEvent("download");
      await page.getByRole("button", { name: "版本与导出" }).click();
      await page.getByRole("link", { name: label, exact: true }).click();
      const downloaded = await pending;
      expect(readFileSync((await downloaded.path())!, "utf-8")).toContain("文档主题总结");
    }
    await expect(notes.locator(".cite-button, .document-sources")).toHaveCount(0);
    await expect(notes.locator(".document-source-label").first()).toContainText("来源：");
    await page.getByRole("button", { name: "原文", exact: true }).click();
    await expect(page.locator(".document-unit").first()).toBeVisible();
    await page.reload();
    await expect(notes.getByRole("heading", { name: "文档主题总结", exact: true })).toBeVisible();
    expect(sourceRequests).toEqual([]);
    await page.getByRole("button", { name: "返回", exact: true }).click();
    const row = page.locator(".file-list tr").filter({ has: page.getByTitle(doc.filename, { exact: true }) });
    await expect(row.locator(".file-name")).toHaveText("文档主题总结");
    await expect(row.locator(".status-pill")).toHaveText("笔记已生成");
  });
}

test("两版本各自下载和跨分页提取预览，旧版本阅读不触发生成", async ({ page, request, owned }, testInfo) => {
  const doc = await upload(request, owned, "多页来源.txt", Array.from({ length: 2300 }, (_, i) => `第${i + 1}行：章节依据`).join("\n"));
  const ids: string[] = [];
  for (let i = 0; i < 3; i++) {
    const result = await (await write(request, "post", `/api/v1/documents/${doc.id}/analyses`)).json();
    ids.push(result.task_id);
    await expect.poll(async () => (await (await request.get(`/api/v1/document-tasks/${result.task_id}`)).json()).status).toBe("succeeded");
  }
  expect((await request.get(`/api/v1/document-analyses/${ids[0]}`)).status()).toBe(409);
  await page.setViewportSize({ width: 598, height: 871 });
  await page.goto(`/#summary/${doc.id}`);
  const notes = page.locator("#document-notes");
  const preview = page.locator(".document-preview details");
  await expect(preview).toBeHidden();
  await expect(page.getByText("解析说明", { exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "版本与导出" }).click();
  await page.getByRole("button", { name: "回到生成" }).click();
  const actions = page.locator(".document-task-actions");
  await expect(actions.getByRole("button")).toHaveText(["重新生成笔记", "查看已生成笔记 ↓"]);
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 871 });
    for (const theme of ["light", "dark"]) {
      if (await page.locator("html").getAttribute("data-theme") !== theme) await page.locator(".theme-toggle").click();
      const [generate, view] = await actions.getByRole("button").evaluateAll(buttons =>
        buttons.map(button => button.getBoundingClientRect().toJSON()));
      expect(Math.abs(generate.y - view.y)).toBeLessThan(1);
      expect(view.x).toBeGreaterThan(generate.x);
      const back = await page.getByRole("button", { name: "← 返回", exact: true }).boundingBox();
      const heading = await page.locator(".document-heading").boundingBox();
      expect(back && heading && Math.abs(back.x - heading.x) < 1 && back.width < heading.width / 2).toBeTruthy();
      await page.evaluate(() => scrollTo(0, 0));
      await page.screenshot({ path: testInfo.outputPath(`document-controls-${width}-${theme}.png`), animations: "disabled" });
    }
  }
  await page.setViewportSize({ width: 598, height: 871 });
  await actions.getByRole("button", { name: /查看已生成笔记/ }).click();
  await page.getByRole("button", { name: "版本与导出" }).click();
  await page.getByRole("button", { name: "上一份笔记", exact: true }).click();
  await page.getByRole("button", { name: "版本与导出" }).click();
  await expect(page.getByRole("link", { name: "下载 TXT", exact: true })).toHaveAttribute("href", new RegExp(ids[1]));
  await page.keyboard.press("Escape");
  await expect(notes.locator(".cite-button, .document-sources")).toHaveCount(0);
  await page.getByRole("button", { name: "原文", exact: true }).click();
  await preview.getByRole("spinbutton", { name: "内容块" }).fill("21");
  await preview.getByRole("button", { name: "定位", exact: true }).click();
  await expect(preview).toHaveAttribute("open");
  await expect(page.locator("#document-unit-D23")).toBeVisible();
  await expect(page.locator(".document-preview .document-unit").first()).toHaveAttribute("id", "document-unit-D21");
  await page.getByRole("button", { name: "原文", exact: true }).click();
  await expect(page.locator("#document-unit-D23")).toBeHidden();
  await expect(preview).toBeHidden();
  await page.screenshot({ path: testInfo.outputPath("document-preview-collapsed.png"), animations: "disabled" });
  await page.getByRole("button", { name: "原文", exact: true }).click();
  await expect(preview).toHaveAttribute("open");
  await expect(page.locator("#document-unit-D23")).toBeVisible();
  await page.getByRole("button", { name: "关闭资料面板" }).click();
  await page.getByRole("button", { name: "版本与导出" }).click();
  await page.getByRole("button", { name: "最新笔记", exact: true }).click();
  await page.getByRole("button", { name: "版本与导出" }).click();
  await expect(page.getByRole("link", { name: "下载 Markdown", exact: true })).toHaveAttribute("href", new RegExp(ids[2]));
  await page.keyboard.press("Escape");
  await notes.scrollIntoViewIfNeeded();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({ path: testInfo.outputPath("document-notes-mobile.png") });
});

test("停止、继续和 API 配置快照保持同一任务，关闭设置取消迟到预检", async ({ page, request, owned }) => {
  const doc = await upload(request, owned, `e2e-document-held-resume-${Date.now()}.txt`, "需要生成的文档原文。");
  await page.goto(`/#summary/${doc.id}`);
  await page.getByRole("button", { name: "生成笔记", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: "生成笔记", exact: true }).click();
  await expect(page.locator("#document-generation .status-pill")).toHaveText("处理中");
  const current = (await (await request.get("/api/v1/documents")).json()).find((row: { id: string }) => row.id === doc.id).latest_task.id;
  await page.getByRole("button", { name: "停止处理", exact: true }).click();
  await expect(page.locator("#document-generation .status-pill")).toHaveText("已停止");
  await page.getByRole("button", { name: "继续处理", exact: true }).click();
  await write(request, "post", `/__test__/documents/${doc.id}/release`);
  await page.getByRole("button", { name: "版本与导出" }).click();
  await page.getByRole("button", { name: "回到生成" }).click();
  await expect(page.locator("#document-generation .status-pill")).toHaveText("已完成");
  const versions = await (await request.get(`/api/v1/documents/${doc.id}/analyses`)).json();
  expect(versions[0].id).toBe(current);
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  await page.route(`**/documents/${doc.id}/analysis-preview?*`, async route => {
    await pending;
    await route.fulfill({ status: 500, json: { error: { message: "迟到预检失败" } } }).catch(() => {});
  });
  await page.getByRole("button", { name: "重新生成笔记", exact: true }).click();
  await page.getByRole("button", { name: "关闭确认页", exact: true }).click();
  release();
  await expect(page.getByRole("alert")).toHaveCount(0);
});

test("超限材料保留预览但禁止生成", async ({ page, request, owned }) => {
  const doc = await upload(request, owned, "超限文档.txt", "字".repeat(100001));
  await page.goto(`/#summary/${doc.id}`);
  await page.locator(".document-preview summary").click();
  await expect(page.locator(".document-unit").first()).toBeVisible();
  await page.getByRole("button", { name: "生成笔记", exact: true }).click();
  await expect(page.getByRole("dialog").getByText(/请拆分文件/)).toBeVisible();
  await expect(page.getByRole("dialog").getByRole("button", { name: "生成笔记", exact: true })).toBeDisabled();
});

test("阅读已保存版本时停止继续只作用于新任务，完成后不打断旧笔记", async ({ page, request, owned }) => {
  const doc = await upload(request, owned, "原笔记.txt", "原文内容及其条件。\n".repeat(200));
  const first = (await (await write(request, "post", `/api/v1/documents/${doc.id}/analyses`)).json()).task_id;
  await expect.poll(async () => (await (await request.get(`/api/v1/document-tasks/${first}`)).json()).status).toBe("succeeded");
  await write(request, "patch", `/api/v1/documents/${doc.id}`, { data: { filename: `e2e-document-held-old-reading-${Date.now()}.txt` } });
  await page.goto(`/#summary/${doc.id}`);
  const notes = page.locator("#document-notes");
  await page.getByRole("button", { name: "版本与导出" }).click();
  await expect(page.getByRole("link", { name: "下载 TXT", exact: true })).toHaveAttribute("href", new RegExp(first));
  await page.getByRole("button", { name: "回到生成" }).click();
  await page.getByRole("button", { name: "重新生成笔记", exact: true }).click();
  await page.getByRole("button", { name: "生成笔记", exact: true }).click();
  await expect(page.locator("#document-generation .status-pill")).toHaveText("处理中");
  const second = (await (await request.get("/api/v1/documents")).json()).find((row: { id: string }) => row.id === doc.id).latest_task.id;
  expect(second).not.toBe(first);
  // 启动新任务会跟随生成进度，此时再明确选中已保存的笔记。
  await page.getByRole("button", { name: "版本与导出" }).click();
  await page.getByRole("button", { name: "最新笔记", exact: true }).click();
  await notes.locator(".summary-section").first().evaluate(el => { el.dataset.retained = "yes"; });
  await page.getByRole("button", { name: "停止处理", exact: true }).click();
  await expect(page.locator("#document-generation .status-pill")).toHaveText("已停止");
  expect((await (await request.get(`/api/v1/document-tasks/${first}`)).json()).status).toBe("succeeded");
  await page.getByRole("button", { name: "继续处理", exact: true }).click();
  await write(request, "post", `/__test__/documents/${doc.id}/release`);
  await expect.poll(async () => (await (await request.get(`/api/v1/document-tasks/${second}`)).json()).status).toBe("succeeded");
  await expect(page.locator("#document-generation")).toHaveCount(0);
  await page.getByRole("button", { name: "版本与导出" }).click();
  await expect(page.getByRole("button", { name: "上一份笔记", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByRole("link", { name: "下载 TXT", exact: true })).toHaveAttribute("href", new RegExp(first));
  await expect(notes.locator(".summary-section").first()).toHaveAttribute("data-retained", "yes");
});

test("快速切换版本取消迟到正文，不覆盖当前阅读或弹旧错误", async ({ page, request, owned }) => {
  const doc = await upload(request, owned, "版本隔离.txt", "不同版本的原文内容。");
  const ids: string[] = [];
  for (let i = 0; i < 2; i++) {
    const result = await (await write(request, "post", `/api/v1/documents/${doc.id}/analyses`)).json();
    ids.push(result.task_id);
    await expect.poll(async () => (await (await request.get(`/api/v1/document-tasks/${result.task_id}`)).json()).status).toBe("succeeded");
  }
  let release!: () => void, reading = false;
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route(`**/document-analyses/${ids[0]}`, async route => {
    reading = true;
    await held;
    await route.fulfill({ status: 500, json: { error: { message: "迟到的正文错误" } } }).catch(() => {});
  });
  await page.goto(`/#summary/${doc.id}`);
  const notes = page.locator("#document-notes");
  await page.getByRole("button", { name: "版本与导出" }).click();
  await expect(page.getByRole("link", { name: "下载 TXT", exact: true })).toHaveAttribute("href", new RegExp(ids[1]));
  await page.getByRole("button", { name: "上一份笔记", exact: true }).click();
  await expect.poll(() => reading).toBe(true);
  await page.getByRole("button", { name: "版本与导出" }).click();
  await page.getByRole("button", { name: "最新笔记", exact: true }).click();
  release();
  await page.getByRole("button", { name: "版本与导出" }).click();
  await expect(page.getByRole("link", { name: "下载 TXT", exact: true })).toHaveAttribute("href", new RegExp(ids[1]));
  await page.keyboard.press("Escape");
  await page.unroute(`**/document-analyses/${ids[0]}`);
  await expect(page.getByRole("alert")).toHaveCount(0);
  await expect(notes.locator(".cite-button, .document-sources")).toHaveCount(0);
});

for (const theme of ["light", "dark"]) test(`文档章节导航使用原文位置，窄屏键盘跳转与${theme}主题`, async ({ page, request, owned }, testInfo) => {
  const doc = await upload(request, owned, `导航-${theme}.txt`, "原文中的核心条件与解释。\n".repeat(1200));
  const { task_id } = await (await write(request, "post", `/api/v1/documents/${doc.id}/analyses`)).json();
  await expect.poll(async () => (await (await request.get(`/api/v1/document-tasks/${task_id}`)).json()).status).toBe("succeeded");
  await page.addInitScript(value => localStorage.setItem("studybuddy-theme", value), theme);
  await page.setViewportSize({ width: 598, height: 871 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(`/#summary/${doc.id}`);
  const notes = page.locator("#document-notes");
  await expect(notes.locator(".summary-section")).toHaveCount(2);
  await expect(notes.locator(".note-markdown strong").last()).toHaveText("主要结论");
  await expect(page.getByText("按文档文字规划章节并生成笔记，可按来源回看原文。", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "下载原文件" })).toHaveCount(0);
  await page.getByRole("button", { name: "版本与导出" }).click();
  await page.getByRole("button", { name: "回到生成" }).click();
  const actions = page.locator(".document-task-actions button");
  const boxes = await actions.evaluateAll(buttons => buttons.map(button => {
    const rect = button.getBoundingClientRect();
    return { left: rect.left, top: rect.top, bottom: rect.bottom, radius: getComputedStyle(button).borderRadius };
  }));
  expect(boxes).toHaveLength(2);
  expect(Math.abs(boxes[0].top - boxes[1].top)).toBeLessThan(1);
  expect(boxes[1].left).toBeGreaterThan(boxes[0].left);
  expect(boxes[1].radius).toBe(boxes[0].radius);
  await actions.last().click();
  await page.getByRole("button", { name: "展开侧边栏" }).click();
  await notes.scrollIntoViewIfNeeded();
  const navigator = page.getByRole("navigation", { name: "笔记章节导航" });
  const marks = navigator.locator(".chapter-mark");
  await expect(marks).toHaveCount(2);
  await marks.last().focus();
  await expect(marks.last()).toContainText("行");
  await expect(marks.last()).not.toContainText("00:");
  await marks.last().press("Enter");
  await expect(notes.locator("#document-note-C2")).toBeFocused();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({ path: testInfo.outputPath(`document-notes-${theme}.png`) });
  await page.getByRole("button", { name: "版本与导出" }).click();
  await page.getByRole("button", { name: "回到生成" }).click();
  await page.getByRole("button", { name: "重新生成笔记", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: /^(重新)?生成笔记$/ });
  const start = dialog.getByRole("button", { name: "生成笔记", exact: true });
  await expect(start).toBeEnabled();
  const cancelBox = await dialog.getByRole("button", { name: "取消", exact: true }).boundingBox();
  const startBox = await start.boundingBox();
  const rowBox = await dialog.locator(".generation-actions").boundingBox();
  expect(Math.abs(startBox!.y - cancelBox!.y)).toBeLessThan(1);
  expect(Math.abs(startBox!.height - cancelBox!.height)).toBeLessThan(2);
  expect(Math.abs(startBox!.x + startBox!.width - rowBox!.x - rowBox!.width + await dialog.locator(".generation-actions").evaluate(el => parseFloat(getComputedStyle(el).paddingRight)))).toBeLessThan(1);
  await page.screenshot({ path: testInfo.outputPath(`document-setup-${theme}.png`) });
  await dialog.getByRole("button", { name: "取消", exact: true }).click();
});

test("简洁PPT小标题来源显示幻灯片范围并可回看", async ({ page, request, owned }, testInfo) => {
  const sample = await request.get("/__test__/document-samples/pptx?unique=true");
  const doc = await upload(request, owned, "简洁页码来源.pptx", await sample.body());
  const { task_id } = await (await write(request, "post", `/api/v1/documents/${doc.id}/analyses`, { data: { note_style: "concise" } })).json();
  await expect.poll(async () => (await (await request.get(`/api/v1/document-tasks/${task_id}`)).json()).status).toBe("succeeded");
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(`/#summary/${doc.id}`);
  const notes = page.locator("#document-notes");
  const source = notes.locator(".note-markdown h2").getByRole("link", { name: "来源：幻灯片 1–幻灯片 2", exact: true });
  await expect(source).toBeVisible();
  await expect(source).toHaveAttribute("href", "#document-unit-D1");
  await source.click();
  await expect(page.locator("#document-unit-D1")).toBeFocused();
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 871 });
    for (const theme of ["light", "dark"]) {
      await page.evaluate(value => document.documentElement.setAttribute("data-theme", value), theme);
      await notes.screenshot({ path: testInfo.outputPath(`slide-range-${width}-${theme}.png`), animations: "disabled" });
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    }
  }
  for (const format of ["txt", "md"]) {
    const exported = await request.get(`/api/v1/document-analyses/${task_id}/notes?format=${format}`);
    expect(await exported.text()).toContain("来源：幻灯片 1–幻灯片 2");
    expect(await exported.text()).not.toContain("#document-unit-");
  }
});

test("简洁文档小标题来源跨页定位、键盘跳转且不影响重点编号", async ({ page, request, owned }, testInfo) => {
  const doc = await upload(request, owned, "简洁来源定位.txt", "循环条件。\n".repeat(2300));
  const response = await write(request, "post", `/api/v1/documents/${doc.id}/analyses`, { data: { note_style: "concise" } });
  const { task_id } = await response.json();
  await expect.poll(async () => (await (await request.get(`/api/v1/document-tasks/${task_id}`)).json()).status).toBe("succeeded");
  const result = await (await request.get(`/api/v1/document-analyses/${task_id}`)).json();
  expect(result.chapters[0].source_ids).toContain("D23");
  const late = (await (await request.get(`/api/v1/documents/${doc.id}/content?offset=20&limit=10`)).json()).units.find((unit: { id: string }) => unit.id === "D23");
  const first = (await (await request.get(`/api/v1/documents/${doc.id}/content?offset=0&limit=10`)).json()).units[0];
  await page.route(`**/api/v1/document-analyses/${task_id}`, route => route.fulfill({ json: { ...result,
    chapters: [{ ...result.chapters[0], markdown: `## 循环条件 $n$ [来源：${late.label}](#document-unit-D23)\n\n介绍循环的条件。\n\n## 循环条件 $n$ [来源：${first.label}](#document-unit-D1)\n\n介绍循环的起点。` }] } }));
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.setViewportSize({ width: 375, height: 871 });
  await page.goto(`/#summary/${doc.id}`);
  const notes = page.locator("#document-notes");
  const preview = page.locator(".document-preview details");
  await expect(preview).toBeHidden();
  await expect(notes.locator(".cite-button")).toHaveCount(0);
  const links = notes.locator(".note-markdown h2 a");
  await expect(links).toHaveCount(2);
  await expect(links.first()).toHaveText(`来源：${late.label}`);
  const position = await page.evaluate(() => window.scrollY);
  await links.first().click();
  await expect(preview).toHaveAttribute("open");
  await expect(page.locator("#document-unit-D23")).toBeFocused();
  await expect(page.locator(".document-unit").first()).toHaveAttribute("id", "document-unit-D21");
  expect(await page.evaluate(() => window.scrollY)).toBe(position);
  await page.getByRole("button", { name: "关闭资料面板" }).click();
  expect(page.url()).toContain(`/#summary/${doc.id}`);
  await links.last().focus();
  await links.last().press("Enter");
  await expect(page.locator("#document-unit-D1")).toBeFocused();
  await page.getByRole("button", { name: "关闭资料面板" }).click();
  expect(page.url()).toContain(`/#summary/${doc.id}`);
  expect((await (await request.get(`/api/v1/note-marks/document/${task_id}`)).json()).marks).toEqual([]);
  const marks = notes.getByRole("button", { name: "标为重点", exact: true });
  await expect(marks).toHaveCount(2);
  await marks.first().click();
  await expect(notes.getByRole("button", { name: "取消重点", exact: true })).toHaveCount(1);
  expect((await (await request.get(`/api/v1/note-marks/document/${task_id}`)).json()).marks)
    .toEqual([{ chapter_id: "S1", heading_index: 1 }]);
  for (const theme of ["light", "dark"]) {
    await page.evaluate(value => document.documentElement.setAttribute("data-theme", value), theme);
    await notes.screenshot({ path: testInfo.outputPath(`concise-heading-sources-${theme}.png`), animations: "disabled" });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  }
});

test("文档草稿追加保留已有章节、来源标签与阅读位置", async ({ page, request, owned }) => {
  const doc = await upload(request, owned, "草稿追加.txt", "前后章节均有原文依据。\n".repeat(400));
  const { task_id } = await (await write(request, "post", `/api/v1/documents/${doc.id}/analyses`)).json();
  await expect.poll(async () => (await (await request.get(`/api/v1/document-tasks/${task_id}`)).json()).status).toBe("succeeded");
  const saved = await (await request.get(`/api/v1/document-tasks/${task_id}`)).json();
  const notes = await (await request.get(`/api/v1/document-analyses/${task_id}`)).json();
  let revision = 1;
  const current = () => ({ ...saved, status: "running", notes_state: "partial", notes_revision: revision });
  await page.route("**/api/v1/documents", route => route.fulfill({ json: [{ ...doc, latest_task: current() }] }));
  await page.route(`**/document-tasks/${task_id}`, route => route.fulfill({ json: current() }));
  await page.route(`**/document-analyses/${task_id}`, route => route.fulfill({ json: {
    ...notes, complete: false, notes_revision: revision, chapters: notes.chapters.slice(0, revision),
    completed_segments: revision, total_segments: 2,
  } }));
  await page.goto(`/#summary/${doc.id}`);
  const body = page.locator("#document-notes");
  await expect(body.locator(".summary-section")).toHaveCount(1);
  await expect(body.locator(".note-markdown strong")).toHaveText("主要结论");
  await expect(body.locator(".cite-button, .document-sources")).toHaveCount(0);
  const sourceLabel = body.locator(".document-source-label").first();
  const sourceText = await sourceLabel.textContent();
  const chapter = body.locator(".summary-section").first();
  await chapter.evaluate(el => { el.dataset.retained = "yes"; });
  await chapter.scrollIntoViewIfNeeded();
  const top = await page.evaluate(() => scrollY);
  revision = 2;
  await expect(body.locator(".summary-section")).toHaveCount(2);
  await expect(chapter).toHaveAttribute("data-retained", "yes");
  await expect(sourceLabel).toHaveText(sourceText!);
  expect(Math.abs(await page.evaluate(() => scrollY) - top)).toBeLessThan(8);
});

test("从阅读页重新生成文档，正文和下载自动跟随新版本，仍可手动回到旧版", async ({ page, request, owned }) => {
  const doc = await upload(request, owned, "重读文档.txt", "同一文档可以生成详尽或简洁笔记。");
  const endpoint = `/api/v1/documents/${doc.id}/analyses`;
  const first = await (await write(request, "post", endpoint, { data: { note_style: "detailed" } })).json();
  await expect.poll(async () => (await (await request.get(`/api/v1/document-tasks/${first.task_id}`)).json()).status).toBe("succeeded");
  await page.goto(`/#summary/${doc.id}`);
  const notes = page.locator("#document-notes");
  await expect(notes.locator(".overview h3")).toHaveText("文档主题总结");
  await page.getByRole("button", { name: "重新生成笔记", exact: true }).click();
  const setup = page.getByRole("dialog", { name: /^(重新)?生成笔记$/ });
  await setup.getByRole("radio", { name: "简洁笔记" }).check();
  const submitted = page.waitForResponse(r => r.url().endsWith(endpoint) && r.request().method() === "POST");
  await setup.getByRole("button", { name: "生成笔记" }).click();
  const second = await (await submitted).json();
  expect(second.task_id).not.toBe(first.task_id);
  await expect(notes.getByRole("heading", { name: "简洁文档重点", exact: true })).toBeVisible();
  await expect(page.locator("#document-notes.reader-paper")).toBeVisible();
  await expect(page.locator("#document-generation")).toHaveCount(0);
  await page.getByRole("button", { name: "版本与导出" }).click();
  const txt = page.getByRole("link", { name: "下载 TXT" });
  await expect(txt).toHaveAttribute("href", `/api/v1/document-analyses/${second.task_id}/notes?format=txt`);
  await page.getByRole("button", { name: "上一份笔记", exact: true }).click();
  await expect(notes.locator(".overview h3")).toHaveText("文档主题总结");
  await page.getByRole("button", { name: "版本与导出" }).click();
  await expect(page.getByRole("link", { name: "下载 TXT" })).toHaveAttribute("href", `/api/v1/document-analyses/${first.task_id}/notes?format=txt`);
});

test("文档材料预检失败能原地重试，成功之前不提交", async ({ page, request, owned }) => {
  const doc = await upload(request, owned, "重试预检.txt", "已有提取内容。");
  const pattern = `**/documents/${doc.id}/analysis-preview?*`;
  let reads = 0;
  await page.route(pattern, route => ++reads === 1
    ? route.fulfill({ status: 503, json: { error: { message: "临时读取失败" } } }) : route.continue());
  await page.goto(`/#summary/${doc.id}`);
  await page.getByRole("button", { name: "生成笔记", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "生成笔记", exact: true });
  const submit = dialog.getByRole("button", { name: "生成笔记", exact: true });
  await expect(submit).toBeDisabled();
  await dialog.getByRole("button", { name: "重试", exact: true }).click();
  await expect(submit).toBeEnabled();
  expect(reads).toBe(2);
  expect(await (await request.get(`/api/v1/documents/${doc.id}/analyses`)).json()).toEqual([]);
});
