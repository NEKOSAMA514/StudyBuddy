import { test, expect, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { readEmptyMindMap, taskResponse } from "./support/taskContract";
import { settingsRead } from "./support/settings";

test.beforeAll(async ({ request }) => {
  expect((await (await request.get("/__test__/identity")).json()).fake_services_used).toBe(true);
});

async function reader(page: Page, kind: "video" | "document", failures = { notes: false, versions: false }, style: "concise" | "detailed" = "concise", extraFiles = 0, thumbnail?: string) {
  let reads = 0;
  const id = `reader-${kind}`, taskId = `${id}-task`;
  const base = { id: taskId, video_id: id, document_id: id, status: "succeeded", stage: "completed",
    created_at: "2026-10-20T00:00:00Z", updated_at: "2026-10-20T00:00:00Z", completed_at: "2026-10-20T00:00:00Z",
    notes_state: "ready", notes_revision: 1, config: {}, timings: {}, warnings: [], error: null };
  const task = kind === "video" ? taskResponse(base) : { ...base, progress: { stage_labels: {}, segment: 1, total_segments: 1 }, request_count: 1 };
  const filename = extraFiles ? "实验课：树和图的遍历与最短路径（演示资料）" + (kind === "video" ? ".mp4" : ".md") : "阅读检查";
  const file = { id, kind, filename, media_info: thumbnail ? { thumbnail } : undefined, duration: 120, format: "md", unit_count: 1,
    character_count: 50, size_bytes: 100, pinned: false, created_at: base.created_at, latest_task: task };
  const result = { note_style: style, format_version: kind === "video" ? 4 : 1, complete: true,
    completed_segments: 1, total_segments: 1, title: "阅读检查", tags: [], overview_paragraphs: [], source_issues: [], evidence_ids: [],
    chapters: [{ chapter_id: "S1", title: "阅读检查", start_seconds: 0, end_seconds: 120, timestamp_basis: "speech", evidence_ids: [], source_ids: [], source_labels: ["原文 1"],
      markdown: "## 小标题 [00:00](#video-time-0)\n\n正文包含 **重点** 与 `inline`。\n\n> 引用需要保持清晰。\n\n```python\n# 注释\nwhile True:\n    print(123, 'text')\n" + "very_long_identifier_".repeat(40) + "\n```\n\n| 标题 | 标题 | 标题 | 标题 | 标题 | 标题 | 标题 | 标题 | 标题 | 标题 | 标题 | 标题 |\n| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |\n| 数据 | 数据 | 数据 | 数据 | 数据 | 数据 | 数据 | 数据 | 数据 | 数据 | 数据 | 数据 |\n\n$$\n" + "x+".repeat(180) + "1\n$$\n\n公式后的正文。" }], model: "fake", prompt_version: "fake", coverage_note: "", basis: [] };
  if (style === "detailed") result.chapters.push({ ...result.chapters[0], chapter_id: "S2", title: "第二章",
    start_seconds: 60, end_seconds: 120, markdown: "另一章正文。" });
  const others = Array.from({ length: extraFiles }, (_, i) => ({ ...file, kind: "document", id: "other-" + i,
    filename: "其他资料" + i + ".md", pinned: i === 0, latest_task: null }));
  const writes: string[] = [];
  await page.route("**/api/v1/**", async route => {
    if (await readEmptyMindMap(route)) return;
    const path = new URL(route.request().url()).pathname;
    if (path === `/api/v1/videos/${id}/content`) return route.fulfill({ contentType: "video/mp4", body: readFileSync(process.env.E2E_VIDEO_PATH!) });
    if (route.request().method() !== "GET") writes.push(path);
    let json: unknown;
    if (path.endsWith("/health")) json = { model_configured: true, supported_video_extensions: ["mp4"], supported_document_extensions: ["md"] };
    else if (path === "/api/v1/videos") json = kind === "video" ? [file] : [];
    else if (path === "/api/v1/documents") json = kind === "document" ? [file, ...others] : others;
    else if (route.request().method() === "GET" && /^\/api\/v1\/note-marks\/(video|document)\/[^/]+$/.test(path)) json = { marks: [] };
    else if (path.endsWith(`/${id}/analyses`)) {
      if (failures.versions) return route.fulfill({ status: 503, json: { error: { message: "版本不可用", error_id: "list", log_saved: true } } });
      json = [task];
    } else if (path.endsWith(`/${taskId}`)) {
      reads++;
      if (failures.notes) return route.fulfill({ status: 503, json: { error: { message: "正文不可用", error_id: "notes", log_saved: true } } });
      json = result;
    }
    else if (path.endsWith("/evidence")) json = [];
    else if (path.endsWith("/playback")) json = { status: "unprepared", direct: true, original_url: `/api/v1/videos/${id}/content`, mime_type: "video/mp4", error: null };
    else if (path.endsWith("/content")) json = { units: [{ id: "D1", label: "原文 1", locator: {}, format: "markdown", text: result.chapters[0].markdown }], total: 1, offset: 0 };
    else if (path.endsWith("/settings/model/profiles")) json = { active_id: "default", profiles: [{ id: "default", name: "测试", model: "fake", base_url: "https://test.invalid", has_token: true, stream: true, json_mode: false, section_concurrency: 3, request_interval_seconds: 3 }] };
    else if (await settingsRead(route)) return;
    else throw new Error(`Unexpected request: ${path}`);
    await route.fulfill({ json });
  });
  await page.goto(`/#summary/${id}`);
  if (failures.notes) await expect(page.getByRole("button", { name: "重新读取笔记" })).toBeVisible();
  else await expect(page.locator(".summary-panel .note-markdown").first()).toBeVisible();
  return { writes, failures, reads: () => reads };
}

for (const kind of ["video", "document"] as const)
test(kind + " 阅读器长文件列表不会盖住封面或截获页签点击", async ({ page }) => {
  await reader(page, kind, undefined, "detailed", 25);
  await expect(page.locator(".reader-filename")).toHaveText("阅读检查");
  await expect(page.locator(".reader-filename")).toHaveAttribute("title", /^实验课：/);
  const tabs = page.locator(".reader-tabs");
  const files = page.getByRole("navigation", { name: "已上传的文件" });
  for (const [width, height] of [[1280, 800], [841, 720], [840, 720], [375, 812], [667, 320]]) {
    await page.setViewportSize({ width, height });
    if (width <= 840) await page.locator("main .sidebar-toggle").click();
    expect((await page.locator(".reader-cover .file-cover").boundingBox())!.width).toBeGreaterThanOrEqual(90);
    await tabs.getByRole("button", { name: "文件列表" }).click();
    await expect(files).toBeInViewport();
    if (width === 1280 || width === 375 || height === 320)
      await page.screenshot({ path: test.info().outputPath("reader-" + width + ".png") });
    const bounds = (await tabs.boundingBox())!;
    expect((await files.boundingBox())!.y).toBeGreaterThanOrEqual(bounds.y + bounds.height);
    await files.locator(".library-item").last().scrollIntoViewIfNeeded();
    await expect(files.locator(".library-item").last()).toBeInViewport();
    expect(await tabs.locator("button").evaluateAll(buttons => buttons.every(button => {
      const box = button.getBoundingClientRect();
      return [.1, .5, .9].every(f => button.contains(document.elementFromPoint(box.x + f * box.width, box.y + box.height / 2)));
    }))).toBe(true);
    await tabs.getByRole("button", { name: "章节目录" }).click();
    await expect(files).not.toBeVisible();
    await tabs.getByRole("button", { name: "重点章节" }).click();
    await expect(page.locator(".chapter-navigator")).toContainText("还没有重点");
    await tabs.getByRole("button", { name: "章节目录" }).click();
    expect(new URL(page.url()).hash).toBe("#summary/reader-" + kind);
    if (width <= 840) await page.locator(".sidebar .desktop-sidebar-toggle").click();
  }
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.locator("main .desktop-sidebar-toggle").click();
  await expect(page.locator(".reader-cover .file-cover strong")).toHaveText("阅读检查");
});

test("工作台、资料库和重点复用平台封面，本地标题按版本显示，坏图回退且不预读正文", async ({ page }) => {
  const created_at = "2026-10-20T00:00:00Z";
  const latest_task = { status: "succeeded", notes_state: "ready", updated_at: created_at };
  const base = { duration: 60, size_bytes: 100, created_at, latest_task };
  const thumbnail = "https://i0.hdslb.com/bfs/archive/abc.jpg";
  const videos = [
    { ...base, id: "platform", filename: "平台课.mp4", media_info: { thumbnail }, note_title: "平台笔记" },
    { ...base, id: "broken", filename: "失效图片.mp4", media_info: { thumbnail: thumbnail + "404" }, note_title: "离线回退" },
    { ...base, id: "local", filename: "实验.mp4", note_title: "本地笔记 v1.2" },
  ];
  const documents = [{ ...base, kind: "document", id: "doc", filename: "原稿.md", format: "md", unit_count: 2, latest_task: null }];
  const mark = { kind: "video", task_id: "old", version: 2, chapter_id: "C1", heading_index: 0, title: "上一版第一章" };
  const items = [videos[0], videos[2]].map(file => ({ ...mark, file_id: file.id, filename: file.filename, note_title: "历史版本 v1.0" }));
  const extra: string[] = [];
  await page.route("https://i0.hdslb.com/**", route => route.request().url() === thumbnail
    ? route.fulfill({ contentType: "image/svg+xml", body: readFileSync("public/download.svg") })
    : route.fulfill({ status: 404, body: "" }));
  await page.route("**/api/v1/**", route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/health")) return route.fulfill({ json: { model_configured: true } });
    if (path.endsWith("/videos")) return route.fulfill({ json: videos });
    if (path.endsWith("/documents")) return route.fulfill({ json: documents });
    if (path.endsWith("/note-marks")) return route.fulfill({ json: { items, total: 2, page: 1, page_size: 20 } });
    extra.push(path);
    return route.fulfill({ status: 404 });
  });
  await page.goto("/");
  const recent = page.locator(".recent-grid");
  await expect(recent.locator('.recent-entry[title="平台课.mp4"] .recent-copy strong')).toHaveText("平台笔记");
  const sidebarFile = page.locator('.library-item[title$="实验.mp4"]').first();
  await expect(sidebarFile.locator(".library-filename")).toHaveText("本地笔记 v1.2");
  await expect(sidebarFile).toHaveAttribute("title", "本地笔记 v1.2\n实验.mp4");
  await expect(recent.locator(".file-cover img")).toHaveCount(1);
  await expect(recent.locator(".file-cover img")).toHaveAttribute("src", thumbnail);
  await expect(recent.locator(".file-cover img")).toHaveJSProperty("complete", true);
  expect(await recent.locator(".file-cover img").evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0);
  await expect(recent.locator(".file-cover strong")).toHaveText(["离线回退", "本地笔记 v1.2"]);
  expect((await recent.locator(".file-cover").first().boundingBox())!.width).toBeGreaterThanOrEqual(
    page.viewportSize()!.width >= 1280 ? 144 : 100);
  await page.locator(".recent-header button").click();
  await page.reload();
  const shelf = page.locator(".shelf-entry");
  await expect(shelf.filter({ hasText: "原稿.md" }).locator(".file-cover strong")).toHaveText("原稿");
  await expect(shelf.filter({ hasText: "本地笔记 v1.2" }).locator(".file-cover strong")).toHaveText("本地笔记 v1.2");
  await expect(shelf.filter({ hasText: "离线回退" }).locator(".file-cover strong")).toHaveText("离线回退");
  await expect(shelf.locator('.file-name[title="实验.mp4"]')).toHaveText("本地笔记 v1.2");
  await expect(shelf.locator('.file-name[title="原稿.md"]')).toHaveText("原稿.md");
  await expect(shelf.locator("img")).toHaveAttribute("src", thumbnail);
  const desktop = page.viewportSize()!;
  expect((await shelf.locator("img").boundingBox())!.width).toBeGreaterThanOrEqual(desktop.width >= 1280 ? 116 : 92);
  await page.screenshot({ path: test.info().outputPath("covers.png") });
  for (const width of [375, 320]) {
    await page.setViewportSize({ width, height: 812 });
    const row = page.locator(".file-list tbody tr").first();
    const name = (await row.locator(".file-name").boundingBox())!;
    const status = (await row.locator(".status-pill").boundingBox())!;
    expect(Math.abs(status.x - name.x)).toBeLessThan(1);
    expect(name.width).toBeGreaterThan(80);
    expect(await page.evaluate(() => document.body.scrollWidth <= innerWidth)).toBe(true);
  }
  await page.setViewportSize(desktop);
  await page.getByRole("link", { name: "我的重点" }).click();
  await expect(page.locator(".marks .file-cover img")).toHaveAttribute("src", thumbnail);
  await expect(page.locator(".marks .file-cover strong")).toHaveText("历史版本 v1.0");
  expect((await page.locator(".marks .file-cover img").boundingBox())!.width).toBeGreaterThanOrEqual(116);
  expect(extra).toEqual([]);
});

test("阅读器使用平台原封面，不以笔记标题覆盖图片", async ({ page }) => {
  const thumbnail = "https://i0.hdslb.com/bfs/archive/reader.jpg";
  await page.route(thumbnail, route => route.fulfill({ contentType: "image/svg+xml", body: readFileSync("public/download.svg") }));
  await reader(page, "video", undefined, "detailed", 0, thumbnail);
  const image = page.locator(".reader-cover .file-cover img");
  await expect(image).toBeVisible();
  await expect(image).toHaveAttribute("src", thumbnail);
  await expect(image).toHaveJSProperty("complete", true);
  expect(await image.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0);
  await expect(page.locator(".reader-cover .file-cover strong")).toHaveCount(0);
});

test("本地视频和文档在生成完成后自动把文件名封面换成笔记标题", async ({ page }) => {
  const created_at = "2026-10-20T00:00:00Z";
  let ready = false;
  await page.route("**/api/v1/**", route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/health")) return route.fulfill({ json: { model_configured: true } });
    const video = path.endsWith("/videos");
    if (!video && !path.endsWith("/documents")) throw new Error("Unexpected request: " + path);
    const file = video ? { id: "video", filename: "课程.mp4", duration: 60 }
      : { id: "doc", kind: "document", filename: "课件.md", format: "md", unit_count: 1 };
    const latest_task = { status: ready ? "succeeded" : "running", updated_at: created_at };
    return route.fulfill({ json: [{ ...file, created_at, size_bytes: 100, latest_task,
      note_title: ready ? (video ? "视频笔记 v1.2" : "文档笔记 v2.0") : undefined }] });
  });
  await page.goto("/#summary");
  const cover = (name: string) => page.locator(".shelf-entry").filter({ has: page.locator(`.file-name[title="${name}"]`) }).locator(".file-cover strong");
  await expect(cover("课程.mp4")).toHaveText("课程");
  await expect(cover("课件.md")).toHaveText("课件");
  ready = true;
  await expect(cover("课程.mp4")).toHaveText("视频笔记 v1.2");
  await expect(cover("课件.md")).toHaveText("文档笔记 v2.0");
});

async function contrast(page: Page, selector: string) {
  return page.locator(selector).evaluate(root => {
    const rgba = (value: string) => {
      const numbers = value.match(/[\d.]+/g)!.map(Number);
      return [numbers[0], numbers[1], numbers[2], numbers[3] ?? 1];
    };
    const over = (fg: number[], bg: number[]) => [...fg.slice(0, 3).map((value, i) => value * fg[3] + bg[i] * (1 - fg[3])), 1];
    function background(el: Element | null): number[] {
      if (!el) return [255, 255, 255, 1];
      return over(rgba(getComputedStyle(el).backgroundColor), background(el.parentElement));
    }
    const luminance = (color: number[]) => color.slice(0, 3).map(v => v / 255)
      .map(v => v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)
      .reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
    const ratio = (a: number[], b: number[]) => (Math.max(luminance(a), luminance(b)) + 0.05) / (Math.min(luminance(a), luminance(b)) + 0.05);
    const failures: string[] = [];
    for (const el of [root, ...root.querySelectorAll("*")]) {
      if (!(el instanceof HTMLElement) || !el.getClientRects().length || getComputedStyle(el).visibility !== "visible" ||
        el.closest(":disabled, [inert], [aria-hidden=true]") || !Array.from(el.childNodes).some(n => n.nodeType === Node.TEXT_NODE && n.textContent?.trim())) continue;
      const bg = background(el), fg = over(rgba(getComputedStyle(el).color), bg);
      if (ratio(fg, bg) < 4.5) failures.push(`${el.tagName}.${el.className}: ${el.textContent?.slice(0, 35)} ${ratio(fg, bg).toFixed(2)}`);
    }
    for (const el of root.querySelectorAll("input:not([type=checkbox]), textarea, select, .api-profile[aria-pressed=true], .note-version-actions button[aria-pressed=true]")) {
      if (!(el instanceof HTMLElement) || !el.getClientRects().length || el.closest(":disabled")) continue;
      const style = getComputedStyle(el), bg = background(el);
      if (ratio(over(rgba(style.borderTopColor), bg), bg) < 3) failures.push(`控件边界 ${el.tagName}`);
      if (el.matches("input, textarea") && el.getAttribute("placeholder") && !(el as HTMLInputElement).value) {
        const color = over(rgba(getComputedStyle(el, "::placeholder").color), bg);
        if (ratio(color, bg) < 4.5) failures.push(`占位文字 ${el.tagName}`);
      }
    }
    const focused = root.querySelector(":focus-visible");
    if (focused) {
      const bg = background(focused.parentElement), style = getComputedStyle(focused);
      if (ratio(over(rgba(style.outlineColor), bg), bg) < 3) failures.push("焦点指示");
    }
    return failures;
  });
}

test("独立内容块与正文等宽，前后留一行且相邻块不叠加", async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem("studybuddy-reader-size", "19");
    localStorage.setItem("studybuddy-reader-spacing", "2.2");
    localStorage.setItem("studybuddy-reader-width", "32");
  });
  await reader(page, "video", undefined, "detailed");
  const content = page.locator(".reader-paper .markdown-content").first();
  await expect(content.locator(".katex-display")).toBeVisible();
  const layout = await content.evaluate(root => {
    const paragraph = root.querySelector(":scope > p")!;
    const { left, right } = paragraph.getBoundingClientRect();
    const lineHeight = parseFloat(getComputedStyle(paragraph).lineHeight);
    return [...root.querySelectorAll(":scope > :is(blockquote, .note-code-block, .markdown-table, .katex-display)")].map(block => {
      const rect = block.getBoundingClientRect();
      const before = rect.top - block.previousElementSibling!.getBoundingClientRect().bottom;
      const after = block.nextElementSibling!.getBoundingClientRect().top - rect.bottom;
      return { name: block.className || block.tagName, offsets: [rect.left - left, rect.right - right, before - lineHeight, after - lineHeight] };
    });
  });
  expect(layout).toHaveLength(4);
  for (const { name, offsets } of layout) {
    for (const offset of offsets) expect(Math.abs(offset), name).toBeLessThan(1);
  }
});

for (const kind of ["video", "document"] as const) for (const style of ["concise", "detailed"] as const)
test(`${kind}-${style}阅读断点与实际正文宽度、控件和代码对比度`, async ({ page }) => {
  test.skip(test.info().project.name !== "desktop-1280", "用例内部已遍历尺寸、主题和侧栏矩阵，只执行一次。");
  const { writes } = await reader(page, kind, undefined, style);
  await page.locator(".summary-panel").scrollIntoViewIfNeeded();
  await expect(page.locator(".chapter-navigator")).toHaveCount(1);
  for (const width of [1280, 841, 840, 701, 700, 375]) {
    await page.setViewportSize({ width, height: 871 });
    for (const collapsed of [false, true]) {
      if (width > 840) {
        const currentlyCollapsed = await page.locator(".shell").evaluate(el => el.classList.contains("sidebar-collapsed"));
        if (currentlyCollapsed !== collapsed) await page.locator("main .desktop-sidebar-toggle").click();
      } else {
        const open = await page.locator(".shell").evaluate(el => el.classList.contains("sidebar-open"));
        if (open && collapsed) await page.locator(".sidebar .desktop-sidebar-toggle").click();
        else if (!open && !collapsed) await page.locator("main .sidebar-toggle").click();
      }
      for (const theme of ["light", "dark"]) {
        await page.locator("html").evaluate((el, theme) => el.setAttribute("data-theme", theme), theme);
        const body = page.locator(".summary-panel .note-markdown").first();
        if (width === 375) expect(await body.evaluate(el => el.getBoundingClientRect().width)).toBeGreaterThanOrEqual(290);
        expect(await body.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
        expect(await page.locator("body").evaluate(el => el.scrollWidth <= innerWidth)).toBe(true);
        for (const selector of [".note-code-block pre", ".markdown-table", ".katex-display"]) {
          const area = body.locator(selector);
          await expect(area).toHaveCSS("overflow-x", "auto");
          expect(await area.evaluate(el => el.scrollWidth > el.clientWidth)).toBe(true);
        }
        expect(await contrast(page, ".summary-panel")).toEqual([]);
        await page.locator(".summary-panel").screenshot({ path: test.info().outputPath(`${kind}-${width}-${collapsed}-${theme}.png`) });
      }
    }
  }
  await page.goto("/#settings");
  const dialog = page.getByRole("dialog", { name: "设置", exact: true });
  await expect(dialog.locator(".api-profile")).toBeVisible();
  await dialog.getByText("高级设置", { exact: true }).click();
  for (const theme of ["light", "dark"]) {
    await page.locator("html").evaluate((el, theme) => el.setAttribute("data-theme", theme), theme);
    await page.keyboard.press("Tab");
    expect(await contrast(page, ".settings-dialog")).toEqual([]);
  }
  expect(writes).toEqual([]);
});


test("文档正文与版本列表独立重读，来源密度不继承正文代码字号", async ({ page }) => {
  const state = await reader(page, "document", { notes: true, versions: true });
  await expect(page.getByRole("button", { name: "重新读取版本列表" })).toBeVisible();
  state.failures.notes = false;
  await page.getByRole("button", { name: "重新读取笔记" }).click();
  await expect(page.locator(".summary-panel .note-markdown")).toBeVisible();
  const reads = state.reads();
  state.failures.versions = false;
  await page.getByRole("button", { name: "重新读取版本列表" }).click();
  await expect(page.getByRole("button", { name: "重新读取版本列表" })).toHaveCount(0);
  expect(state.reads()).toBe(reads);
  await page.getByRole("button", { name: "原文", exact: true }).click();
  const source = page.locator('.document-preview .note-markdown[data-density="source"]');
  await expect(source).toHaveCSS("font-size", "14px");
  await expect(source.locator("h2")).toHaveCSS("font-size", "20px");
  await expect(source.locator("pre")).toHaveCSS("font-size", "14px");
  await expect(source.locator(".note-code-toolbar")).toHaveCSS("font-size", "12px");
  expect(state.writes).toEqual([]);
});
