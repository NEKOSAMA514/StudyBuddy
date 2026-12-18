import { test, expect, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { readEmptyMindMap, taskResponse } from "./support/taskContract";
import type { Result } from "../src/types";

function chapters(count: number, prefix = "章节") {
  return Array.from({ length: count }, (_, index) => ({
    chapter_id: `C${index + 1}`, title: `${prefix}${index + 1}`,
    markdown: Array.from({ length: 6 }, () => "这是一段用于验证长章节阅读位置的正文，解释概念之间的因果关系。").join("\n\n"),
    start_seconds: index * 10, end_seconds: (index + 1) * 10,
    timestamp_basis: "speech" as const, evidence_ids: ["speech-1"],
  }));
}

async function workspace(page: Page, count = 5, running = false, latestNotes?: Partial<Result>) {
  const result = (size: number, prefix?: string): Result => ({ format_version: 4, title: "章节导航测试", tags: [],
    overview_paragraphs: ["本笔记用于测试章节导航。"], chapters: chapters(size, prefix),
    source_issues: [], evidence_ids: ["speech-1"], model: "fake", prompt_version: "fake", basis: [], coverage_note: "" });
  const task = (id: string, date: string, video = "first") => ({ id, video_id: video,
    status: "succeeded", stage: "completed", notes_state: "ready", notes_revision: 1,
    created_at: date, updated_at: date, config: {}, warnings: [], timings: {}, error: null });
  const state = {
    current: task("latest", "2026-10-20T00:00:00Z"),
    old: task("previous", "2026-10-19T00:00:00Z"),
    other: task("other", "2026-10-20T00:00:00Z", "second"),
    results: { latest: { ...result(count), ...latestNotes }, previous: result(3, "旧章"), other: result(2, "另一个视频") },
  };
  if (!count) Object.assign(state.current, { notes_state: "none", config: { outline_preview: "只有材料导览，暂无章节正文。" } });
  if (running) Object.assign(state.current, { status: "running", stage: "segments", notes_state: "partial" });
  await page.route("**/api/v1/**", async route => {
    if (await readEmptyMindMap(route)) return;
    const path = new URL(route.request().url()).pathname;
    let body: unknown;
    if (path === "/api/v1/health") body = { model_configured: true, max_upload_bytes: 2147483648, max_duration_seconds: 7200 };
    else if (path === "/api/v1/documents") body = [];
    else if (route.request().method() === "GET" && /^\/api\/v1\/note-marks\/video\/[^/]+$/.test(path)) body = { marks: [] };
    else if (path === "/api/v1/videos") body = [state.current, state.other].map(item => ({
      id: item.video_id, filename: `${item.video_id}.mp4`, duration: 120, size_bytes: 1000,
      created_at: item.created_at, media_info: { container: "mp4" }, latest_task: taskResponse(item),
    }));
    else if (path.endsWith("/analyses")) body = path.includes("/first/")
      ? (running ? [] : [state.current, state.old]).map(taskResponse) : [taskResponse(state.other)];
    else if (path.includes("/tasks/")) body = taskResponse(state.current);
    else if (path.includes("/analyses/")) body = state.results[path.split("/").at(-1)! as keyof typeof state.results];
    else if (path.endsWith("/evidence")) body = [{ id: "speech-1", kind: "speech", start_seconds: 0,
      end_seconds: 1, text: "模拟原始依据。", image_name: null, confidence: null }];
    else if (path.endsWith("/playback")) body = { direct: true, status: "unprepared", mime_type: "video/mp4",
      original_url: path.replace("/playback", "/content"), url: null, error: null };
    else if (path.endsWith("/content")) {
      const media = readFileSync(process.env.E2E_VIDEO_PATH!);
      const range = /bytes=(\d+)-(\d*)/.exec(route.request().headers().range || "");
      const start = Number(range?.[1] || 0), end = range?.[2] ? Number(range[2]) : media.length - 1;
      await route.fulfill({ status: range ? 206 : 200, contentType: "video/mp4", body: media.subarray(start, end + 1),
        headers: { "Accept-Ranges": "bytes", ...(range ? { "Content-Range": `bytes ${start}-${end}/${media.length}` } : {}) } });
      return;
    } else { await route.fulfill({ status: 404, json: {} }); return; }
    await route.fulfill({ json: body });
  });
  await page.goto("/#summary/first");
  await expect(page.locator("#video-notes")).toBeVisible();
  if (count) await expect(page.locator("#note-block-C1 .note-markdown")).toContainText("因果关系");
  return state;
}

async function scrollTo(page: Page, id: string, offset = 80) {
  await page.locator(id).evaluate((element, top) => window.scrollBy({ top: element.getBoundingClientRect().top - top, behavior: "instant" }), offset);
}

test.beforeEach(async ({ request }) => {
  expect((await (await request.get("/__test__/identity")).json()).fake_services_used).toBe(true);
});

test("点击章节跳转且不改变视频位置，手动滚动长章节更新高亮", async ({ page }) => {
  await workspace(page);
  const nav = page.getByRole("navigation", { name: "笔记章节导航" });
  await expect(nav).toBeVisible();
  await scrollTo(page, "#video-notes");
  await expect(nav.getByRole("button")).toHaveCount(5);
  await expect(nav.locator("[aria-current]")).toContainText("章节1");
  await expect.poll(() => page.locator("video").evaluate((video: HTMLVideoElement) => video.readyState)).toBeGreaterThan(0);
  await page.locator("video").evaluate((video: HTMLVideoElement) => { video.pause(); video.currentTime = 7; });
  const mark = nav.getByRole("button", { name: "跳转到第 3 章：章节3", exact: true });
  await mark.hover();
  await expect(mark).toContainText("00:20–00:30");
  await mark.click();
  await expect(mark).toHaveAttribute("aria-current", "location");
  await expect.poll(() => page.locator("#note-block-C3").evaluate(el => Math.abs(el.getBoundingClientRect().top - 80))).toBeLessThan(2);
  await expect.poll(() => page.locator("video").evaluate((video: HTMLVideoElement) => video.currentTime)).toBe(7);
  await scrollTo(page, "#note-block-C2", -120);
  await expect(nav.getByRole("button", { name: "跳转到第 2 章：章节2", exact: true })).toHaveAttribute("aria-current", "location");
  await page.evaluate(() => { const spacer = document.createElement("div"); spacer.style.height = "1500px"; document.body.append(spacer); });
  await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
  await expect(nav).toBeVisible();
});

for (const version of [5, 6] as const) {
  test(`v${version} 章节预览和回看分别显示相隔的时间范围`, async ({ page }) => {
    const [first, second] = chapters(2);
    await workspace(page, 2, false, { format_version: version, chapters: [{
      chapter_id: first.chapter_id, title: first.title, markdown: first.markdown, evidence_ids: first.evidence_ids,
      timestamp_basis: version === 6 ? "frame" : undefined,
      time_ranges: [
        { start_seconds: 5, end_seconds: 12, ...(version === 5 ? { timestamp_basis: "frame" } : {}) },
        { start_seconds: 37, end_seconds: 46, ...(version === 5 ? { timestamp_basis: "speech" } : {}) },
      ],
    }, second], source_issues: version === 5 ? [{
      id: "I1", chapter_id: "C1", kind: "source_issue", quote: null, reason: "用词存疑。", evidence_ids: ["speech-1"],
      critical: false, time_ranges: [{ start_seconds: 7, end_seconds: 8, timestamp_basis: "frame" },
        { start_seconds: 39, end_seconds: 40, timestamp_basis: "speech" }],
    }] : [] });
    await scrollTo(page, "#video-notes");
    await page.getByRole("button", { name: "跳转到第 1 章：章节1", exact: true }).hover();
    await expect(page.locator(".chapter-mark").first()).toContainText("00:05–00:12、00:37–00:46");

    const video = page.locator("video");
    await expect.poll(() => video.evaluate((element: HTMLVideoElement) => element.readyState)).toBeGreaterThan(0);
    const buttons = page.locator("#note-block-C1 .note-time-ranges button");
    await expect(buttons).toHaveText(["00:05–00:12 画面采样", `00:37–00:46${version === 6 ? " 画面采样" : ""}`]);
    await buttons.nth(0).click();
    await expect.poll(() => video.evaluate((element: HTMLVideoElement) => element.currentTime)).toBe(5);
    await page.getByRole("button", { name: "播放器", exact: true }).click();
    await buttons.nth(1).click();
    await expect.poll(() => video.evaluate((element: HTMLVideoElement) => element.currentTime)).toBe(37);
    if (version === 5) {
      const issues = page.getByRole("complementary", { name: "存疑部分" });
      await issues.getByText("存疑部分：", { exact: true }).click();
      const issueButtons = issues.locator(".note-time-ranges button");
      await expect(issueButtons).toHaveText(["00:07–00:08 画面采样", "00:39–00:40"]);
      await issueButtons.nth(1).click();
      await expect.poll(() => video.evaluate((element: HTMLVideoElement) => element.currentTime)).toBe(39);
    }
  });
}

test("键盘跳转尊重减少动态效果设置，预览与焦点关联", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await workspace(page);
  await scrollTo(page, "#video-notes");
  const marks = page.getByRole("navigation", { name: "笔记章节导航" }).getByRole("button");
  await marks.nth(0).focus();
  await page.keyboard.press("Tab");
  await expect(marks.nth(1)).toBeFocused();
  await expect(marks.nth(1)).toContainText("章节2");
  await expect(marks.nth(1)).toHaveAttribute("aria-controls", "note-block-C2");
  await page.evaluate(() => {
    const scroll = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = function(options) {
      (window as any).chapterScrollBehavior = (options as ScrollIntoViewOptions)?.behavior;
      scroll.call(this, options);
    };
  });
  await page.keyboard.press("Enter");
  await expect.poll(() => page.evaluate(() => (window as any).chapterScrollBehavior)).toBe("auto");
  await expect(marks.nth(1)).toHaveAttribute("aria-current", "location");
  await marks.nth(2).focus();
  await page.keyboard.press("Space");
  await expect(marks.nth(2)).toHaveAttribute("aria-current", "location");
});

test("大量章节只滚动导航内部，操作导航时不自动挪动目录", async ({ page }) => {
  await workspace(page, 60);
  await scrollTo(page, "#note-block-C45");
  const rail = page.locator(".chapter-navigator");
  await expect(page.locator('.chapter-mark[data-chapter="C45"]')).toHaveAttribute("aria-current", "location");
  await expect.poll(() => rail.evaluate(el => el.scrollTop)).toBeGreaterThan(0);
  expect(await rail.evaluate(el => el.clientHeight < innerHeight && el.scrollHeight > el.clientHeight)).toBe(true);
  await rail.hover();
  await rail.evaluate(el => { el.scrollTop = 0; });
  await scrollTo(page, "#note-block-C46");
  await expect(page.locator('.chapter-mark[data-chapter="C46"]')).toHaveAttribute("aria-current", "location");
  expect(await rail.evaluate(el => el.scrollTop)).toBe(0);
  await page.mouse.move(100, 100);
  await scrollTo(page, "#note-block-C47");
  await expect.poll(() => rail.evaluate(el => el.scrollTop)).toBeGreaterThan(0);
});

test("生成失败后从阅读工具栏定位到错误和重试操作", async ({ page }) => {
  const state = await workspace(page, 5, true);
  const failure = page.getByRole("button", { name: "生成失败", exact: true });
  await expect(failure).toHaveCount(0);
  Object.assign(state.current, { status: "failed", error: { message: "模型输出被截断" } });
  await expect(failure).toBeVisible();
  await scrollTo(page, "#note-block-C4");
  await failure.click();
  const panel = page.locator("#generation-progress");
  await expect(panel).toBeFocused();
  await expect(panel).toBeInViewport();
  await expect(panel).toContainText("模型输出被截断");
  await expect(panel.getByRole("button", { name: /重试任务/ })).toBeVisible();
});

for (const sidebar of ["收起", "展开", "移动端关闭"] as const) {
  test(`侧栏${sidebar}时的笔记完成提示`, async ({ page }) => {
    if (sidebar === "移动端关闭") await page.setViewportSize({ width: 375, height: 800 });
    const state = await workspace(page, 3, true);
    const notice = page.locator(".completion-notice");
    if (sidebar === "收起") await page.getByRole("button", { name: "折叠侧边栏" }).click();
    await expect(page.locator(".reader-generation")).toBeVisible();
    await expect(notice).toHaveCount(0);
    Object.assign(state.current, { status: "succeeded", stage: "completed", notes_state: "ready" });
    await expect(page.locator(".reader-generation")).toHaveCount(0);
    if (sidebar !== "展开") {
      await expect(notice).toContainText("笔记已生成");
      await expect(notice).toContainText("first.mp4");
      await expect(notice).toBeInViewport();
      const rail = await page.locator(".compact-chapters").boundingBox();
      if (rail) expect((await notice.boundingBox())!.x).toBeGreaterThanOrEqual(rail.x + rail.width);
      await expect(notice).toHaveCount(0, { timeout: 6000 });
      await page.reload();
      await expect(page.locator(".reader-paper")).toBeVisible();
    }
    await expect(notice).toHaveCount(0);
  });
}

test("分段追加和展开依据保留阅读位置与已有节点", async ({ page }) => {
  const state = await workspace(page, 3, true);
  await scrollTo(page, "#note-block-C2", 90);
  await page.locator("#note-block-C2 .cite-button").click();
  await page.locator("#note-block-C1").evaluate(el => { el.dataset.retained = "yes"; });
  const position = await page.evaluate(() => window.scrollY);
  state.results.latest.chapters.push(...chapters(5).slice(3));
  state.current.notes_revision++;
  await expect(page.locator(".chapter-mark")).toHaveCount(5);
  await expect(page.locator("#note-block-C1")).toHaveAttribute("data-retained", "yes");
  await expect(page.locator("#note-block-C2 .cite-button")).toHaveAttribute("aria-expanded", "true");
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeCloseTo(position, 0);
  await expect(page.locator('.chapter-mark[data-chapter="C2"]')).toHaveAttribute("aria-current", "location");
  // A size change above the reading line must update the active chapter even without scrolling.
  await page.evaluate(() => { document.documentElement.style.overflowAnchor = "none"; });
  await page.locator("#note-block-C1").evaluate(el => { el.style.minHeight = "2000px"; });
  await expect(page.locator('.chapter-mark[data-chapter="C1"]')).toHaveAttribute("aria-current", "location");
});

test("切换笔记版本和视频更新导航，不保留旧章节预览", async ({ page }) => {
  const state = await workspace(page);
  state.results.previous.title = "上一版 v1.0";
  state.results.other.title = "另一份笔记";
  const cover = page.locator(".reader-cover .file-cover strong");
  await expect(cover).toHaveText("章节导航测试");
  await scrollTo(page, "#video-notes");
  await page.locator(".chapter-mark").nth(1).hover();
  await page.getByRole("button", { name: "版本与导出" }).click();
  await page.getByRole("button", { name: "上一份笔记", exact: true }).click();
  await expect(page.locator(".chapter-mark")).toHaveCount(3);
  await expect(page.locator(".chapter-mark").first()).toHaveAttribute("aria-label", /旧章1/);
  await expect(page.locator(".chapter-mark").first()).not.toContainText("章节1");
  await expect(cover).toHaveText("上一版 v1.0");
  await expect(page.locator(".reader-filename")).toHaveText("上一版 v1.0");
  await expect(page.locator(".reader-filename")).toHaveAttribute("title", /[.]mp4$/);
  await expect(page.locator(".reader-cover strong[title]")).toHaveText("上一版 v1.0");
  await page.getByRole("button", { name: "版本与导出" }).click();
  await page.getByRole("button", { name: "最新笔记", exact: true }).click();
  await expect(page.locator(".chapter-mark")).toHaveCount(5);
  await expect(cover).toHaveText("章节导航测试");
  await page.evaluate(() => { location.hash = "summary/second"; });
  await expect(page.locator("#note-block-C1 h3")).toHaveText("另一个视频1");
  await expect(cover).toHaveText("另一份笔记");
  await scrollTo(page, "#video-notes");
  await expect(page.locator(".chapter-mark")).toHaveCount(2);
});

for (const count of [0, 1]) test(`${count}章时按有无正文显示目录`, async ({ page }) => {
  await workspace(page, count);
  await scrollTo(page, "#video-notes");
  await expect(page.locator(".chapter-navigator")).toHaveCount(count);
});

for (const theme of ["light", "dark"]) test(`${theme}主题窄屏目录收起后不遮挡正文`, async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 740 });
  await page.addInitScript(value => localStorage.setItem("studybuddy-theme", value), theme);
  await workspace(page);
  await page.getByRole("button", { name: "展开侧边栏" }).click();
  const first = page.locator(".chapter-mark").first();
  await expect(first).toBeInViewport();
  await page.locator(".chapter-mark").nth(1).click();
  await expect(first).not.toBeInViewport();
  await expect(page.locator("#note-block-C2")).toBeFocused();
  const body = (await page.locator("#note-block-C1 .note-markdown").boundingBox())!;
  expect(body.width).toBeGreaterThanOrEqual(330);
  const top = page.getByRole("button", { name: "回到顶端" });
  await expect(top).toBeInViewport();
  const mark = (await page.locator("#note-block-C2 .note-mark-button").boundingBox())!;
  expect(mark.x + mark.width, "章节重点按钮不应随滚动经过回顶按钮下面").toBeLessThanOrEqual((await top.boundingBox())!.x);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test("原生画中画由播放器和时间戳共用，浏览器关闭后同步收起", async ({ page }) => {
  await workspace(page);
  const video = page.locator("video");
  const toggle = page.getByRole("button", { name: "播放器", exact: true });
  const inPip = () => video.evaluate(el => document.pictureInPictureElement === el);
  await expect.poll(() => video.evaluate(el => el.videoWidth)).toBeGreaterThan(0);
  await scrollTo(page, "#note-block-C2");
  const before = await page.evaluate(() => window.scrollY);
  await toggle.click();
  await expect.poll(inPip).toBe(true);
  await expect(toggle).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator(".player-panel")).toBeHidden();
  await page.locator("#note-block-C2 .time-button").click();
  await expect.poll(() => video.evaluate(el => el.currentTime)).toBe(10);
  expect(await inPip()).toBe(true);
  expect(await page.evaluate(() => window.scrollY)).toBe(before);
  await video.evaluate(el => el.play());
  await page.evaluate(() => document.exitPictureInPicture());
  await expect(toggle).toHaveAttribute("aria-pressed", "false");
  expect(await video.evaluate(el => el.paused)).toBe(true);
  await expect(page.locator(".player-panel")).toBeHidden();
  await page.locator("#note-block-C2 .time-button").click();
  await expect.poll(inPip).toBe(true);
  await toggle.click();
  await expect.poll(inPip).toBe(false);
});

test("浏览器拒绝画中画时按竖屏原比例显示，浏览器接管后移除占位", async ({ page }) => {
  await workspace(page);
  const video = page.locator("video");
  await video.evaluate(async el => {
    const canvas = document.createElement("canvas");
    canvas.width = 270;
    canvas.height = 480;
    const context = canvas.getContext("2d")!;
    el.srcObject = canvas.captureStream(5);
    context.fillRect(0, 0, 270, 480);
    el.muted = true;
    await el.play();
    el.requestPictureInPicture = () => Promise.reject(new DOMException("Denied", "NotAllowedError"));
  });
  await page.getByRole("button", { name: "播放器", exact: true }).click();
  const panel = page.locator(".player-panel");
  await expect(panel).toBeVisible();
  const box = (await panel.boundingBox())!;
  expect(box.width / box.height).toBeCloseTo(9 / 16, 2);
  await expect(panel.locator(".panel-header, .player-actions, .player-caption, .player-grip")).toHaveCount(0);
  await video.evaluate(el => HTMLVideoElement.prototype.requestPictureInPicture.call(el).then(() => {}));
  await expect(panel).toBeHidden();
  await page.evaluate(() => document.exitPictureInPicture());
  await expect(panel).toBeHidden();
});

test("不支持画中画时可拖到标题栏上方，缩放定位和收起不改变阅读位置", async ({ page }) => {
  await page.addInitScript(() => Object.defineProperty(document, "pictureInPictureEnabled", { value: false }));
  await workspace(page);
  await scrollTo(page, "#note-block-C2");
  const paragraph = page.locator("#note-block-C2 .note-markdown p").first();
  const measure = () => paragraph.evaluate(el => {
    const { x, y, width } = el.getBoundingClientRect();
    return { x, y, width, scroll: window.scrollY };
  });
  const before = await measure();
  const panel = page.locator(".player-panel");
  await expect(panel).not.toBeVisible();
  await page.locator("#note-block-C2 .time-button").click();
  await expect(panel).toBeVisible();
  await expect.poll(() => page.locator("video").evaluate(video => video.currentTime)).toBe(10);
  const initial = (await panel.boundingBox())!;
  expect(initial.x + initial.width).toBeGreaterThan(page.viewportSize()!.width - 50);
  expect(await measure()).toEqual(before);
  const drag = async (selector: string, dx: number, dy: number) => {
    const rect = (await page.locator(selector).boundingBox())!;
    await page.mouse.move(rect.x + 12, rect.y + 12);
    await page.mouse.down();
    await page.mouse.move(rect.x + 12 + dx, rect.y + 12 + dy, { steps: 4 });
    await page.mouse.up();
  };
  await drag(".player-drag", -130, 85);
  const moved = (await panel.boundingBox())!;
  expect(moved.x).toBeCloseTo(initial.x - 130, 0);
  expect(moved.y).toBeCloseTo(initial.y + 85, 0);
  await drag(".player-resize", -90, 45);
  expect((await panel.boundingBox())!.width).toBeGreaterThan(initial.width + 80);
  expect(await measure()).toEqual(before);
  await drag(".player-drag", 0, -moved.y);
  expect((await panel.boundingBox())!.y).toBeCloseTo(0, 0);
  expect(await panel.evaluate(el => {
    const box = el.getBoundingClientRect();
    return el.contains(document.elementFromPoint(box.x + 24, 12));
  })).toBe(true);
  await page.getByRole("button", { name: "关闭播放器" }).click();
  await expect(panel).not.toBeVisible();
  expect(await measure()).toEqual(before);
  await page.getByRole("button", { name: "播放器", exact: true }).click();
  expect(await page.locator("video").evaluate(video => video.currentTime)).toBe(10);
  await page.setViewportSize({ width: 375, height: 640 });
  await expect.poll(async () => (await panel.boundingBox())!.x).toBeGreaterThanOrEqual(0);
  await expect(page.getByRole("button", { name: "关闭播放器" })).toBeInViewport();
});

test("目录按正文标题导航，侧栏切换文件、重点和阅读设置", async ({ page }) => {
  const items = chapters(4);
  items[0].markdown += "\n\n#### 为什么？\n\n展开细节。";
  await workspace(page, 4, false, { chapters: items });
  await page.getByRole("button", { name: "为什么？" }).click();
  await expect(page.locator("#note-block-C1 h4")).toBeFocused();
  await page.getByRole("button", { name: "重点章节" }).click();
  await expect(page.locator(".chapter-navigator")).toContainText("还没有重点");
  await page.getByRole("button", { name: "文件列表", exact: true }).click();
  await expect(page.locator("a.library-item").last()).toHaveAttribute("href", "#summary/second");
  await page.getByRole("button", { name: "阅读设置" }).click();
  await page.getByRole("slider", { name: /字号/ }).press("ArrowRight");
  await expect(page.locator(".note-markdown").first()).toHaveCSS("font-size", "18px");
  await page.reload();
  await expect(page.locator(".note-markdown").first()).toHaveCSS("font-size", "18px");
});

test("依据和字幕在右侧定位，不挤压正文，生成视图可以返回阅读", async ({ page }) => {
  await page.addInitScript(() => Object.defineProperty(document, "pictureInPictureEnabled", { value: false }));
  await workspace(page);
  await scrollTo(page, "#note-block-C2");
  const heading = page.locator("#note-block-C2 .note-heading");
  const before = await heading.boundingBox();
  await page.locator("#note-block-C2 .cite-button").click();
  await expect(page.locator(".reader-aside")).toContainText("模拟原始依据");
  await page.locator(".citation-content").click();
  await expect(page.locator(".floating-player")).toBeVisible();
  await page.getByRole("button", { name: "字幕", exact: true }).click();
  const drawer = page.locator(".reader-aside");
  await drawer.locator(".evidence-item summary").first().click();
  await drawer.locator(".evidence-body .time-button").first().click();
  expect((await drawer.boundingBox())!.y).toBeGreaterThan(await page.locator(".floating-player").evaluate(el => el.getBoundingClientRect().bottom));
  expect(await heading.boundingBox()).toEqual(before);
  await page.getByRole("button", { name: "关闭资料面板" }).click();
  await page.getByRole("button", { name: "关闭播放器" }).click();
  await page.getByRole("button", { name: "版本与导出" }).click();
  await page.getByRole("button", { name: "回到生成" }).click();
  await expect(page.locator("#generation-progress")).toBeVisible();
  await page.locator(".return-to-notes").click();
  await expect(page.locator(".reader-paper")).toBeVisible();
  await expect(page.locator("#generation-progress")).not.toBeVisible();
});

test("折叠后用数字轨道定位、返回刚才并快捷切换版本", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 871 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await workspace(page, 16);
  await scrollTo(page, "#note-block-C3");
  const y = await page.evaluate(() => window.scrollY);
  await page.getByRole("button", { name: "折叠侧边栏" }).click();
  const rail = page.getByRole("navigation", { name: "章节速览" });
  await expect(rail.getByRole("button")).toHaveCount(16);
  const entry = rail.getByRole("button", { name: "第 6 章：章节6" });
  await entry.click();
  await expect(page.locator("#note-block-C6")).toBeFocused();
  await expect(entry).toHaveAttribute("aria-current", "location");
  await expect(page.locator(".reader-position")).toHaveText("第 6 章 · 章节6");
  await page.getByRole("button", { name: "回到刚才" }).click();
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeCloseTo(y, 0);
  await page.getByRole("button", { name: "上一版", exact: true }).click();
  await expect(rail.getByRole("button")).toHaveCount(3);
  await expect(rail.getByRole("button", { name: /旧章1/ })).toBeVisible();
  await page.getByRole("button", { name: "最新版", exact: true }).click();
  await expect(rail.getByRole("button")).toHaveCount(16);
  for (const width of [980, 887, 701, 375, 320]) {
    await page.setViewportSize({ width, height: 790 });
    expect(await page.locator(".topbar").evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
    await expect(page.getByRole("button", { name: "重新生成笔记", exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "版本与导出" })).toBeVisible();
  }
});

test("目录拖到最宽并跳转后，阅读工具不会重叠或移出屏幕", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await workspace(page, 20);
  const handle = page.getByRole("separator", { name: "调整侧栏宽度" });
  const box = (await handle.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(530, box.y + box.height / 2);
  await page.mouse.up();
  await expect(handle).toHaveAttribute("aria-valuenow", "460");
  await page.getByRole("button", { name: "跳转到第 6 章：章节6" }).click();
  await expect(page.getByRole("button", { name: "回到刚才" })).toBeVisible();
  for (const width of [1280, 1150, 1060, 1024, 981, 980, 887, 841, 840, 790, 701, 700, 390, 375, 366, 320]) {
    await page.setViewportSize({ width, height: 800 });
    const issues = await page.locator(".topbar").evaluate(top => {
      const failures: string[] = [];
      const buttons = Array.from(top.querySelectorAll<HTMLElement>("button"))
        .filter(b => b.offsetWidth && !b.closest(".compact-chapters"));
      if (document.documentElement.scrollWidth > innerWidth) failures.push("页面横向滚动");
      for (const button of buttons) {
        const bounds = button.getBoundingClientRect();
        const name = button.getAttribute("aria-label") || button.innerText;
        if (bounds.left < 0 || bounds.right > innerWidth ||
          !button.contains(document.elementFromPoint(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2))) {
          failures.push(name + " 不可点击");
        }
        for (const other of buttons) {
          if (other === button) continue;
          const rect = other.getBoundingClientRect();
          if (bounds.left < rect.right && bounds.right > rect.left && bounds.top < rect.bottom && bounds.bottom > rect.top) {
            failures.push(name + " 与 " + (other.getAttribute("aria-label") || other.innerText) + " 重叠");
          }
        }
      }
      return failures;
    });
    expect(issues, String(width)).toEqual([]);
    if (width === 701 || width === 700) {
      await expect(page.locator(".sidebar")).toBeHidden();
      const column = await page.locator("#note-block-C1 .note-markdown").boundingBox();
      expect(column!.width).toBeGreaterThan(590);
    }
    for (const name of ["阅读设置", "版本与导出", "重新生成笔记", "返回", "上一版"]) {
      await expect(page.getByRole("button", { name, exact: true })).toBeInViewport({ ratio: 1 });
    }
  }
});
