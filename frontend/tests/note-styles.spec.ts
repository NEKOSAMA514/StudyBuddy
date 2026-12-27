import { test, expect, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { noteGenerationBudgets } from "./support/settings";

test.beforeEach(async ({ request }) => {
  expect((await (await request.get("/__test__/identity")).json()).fake_services_used).toBe(true);
  await request.put("/api/v1/settings/model", { data: { token: "fake-style-browser", stream: false } });
  await request.put("/api/v1/settings/note-style", { data: { note_style: "detailed", summary_prompt: "", ...noteGenerationBudgets } });
});

async function screenshots(page: Page, name: string) {
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 871 });
    for (const theme of ["light", "dark"]) {
      await page.locator("html").evaluate((el, value) => el.setAttribute("data-theme", value), theme);
      await page.screenshot({ path: test.info().outputPath(`${name}-${width}-${theme}.png`), animations: "disabled" });
      expect(await page.locator("body").evaluate(el => el.scrollWidth <= window.innerWidth)).toBe(true);
    }
  }
}

for (const kind of ["video", "document"] as const) {
  test(`${kind}简洁与详尽共用阅读层级，宽窄明暗下保持正文排版`, async ({ page, request }) => {
    const video = kind === "video";
    const files = video ? "videos" : "documents";
    const tasks = video ? "tasks" : "document-tasks";
    const analyses = video ? "analyses" : "document-analyses";
    const uploaded = await request.post(`/api/v1/${files}`, { multipart: { file: {
      name: video ? "阅读层级.mp4" : "阅读层级.txt", mimeType: video ? "video/mp4" : "text/plain",
      // Layout checks need a saved note, without the 120-second fixture's 60 delayed OCR calls.
      buffer: video ? Buffer.concat([readFileSync(join(process.env.E2E_MEDIA_DIR!, "sample-vp9.mp4")), Buffer.from(`typography-${test.info().project.name}`)])
        : Buffer.from(`原理、例题和适用条件。${test.info().project.name}`),
    } } });
    const file = await uploaded.json();
    for (const style of ["concise", "detailed"]) {
      const created = await (await request.post(`/api/v1/${files}/${file.id}/analyses`, { data: { note_style: style } })).json();
      await expect.poll(async () => (await (await request.get(`/api/v1/${tasks}/${created.task_id}`)).json()).status).toBe("succeeded");
      await page.route(`**/api/v1/${analyses}/${created.task_id}`, async route => {
        const response = await route.fetch();
        const result = await response.json();
        result.title = "循环结构：概念与应用";
        const time = video && style === "concise" ? " [00:00](#video-time-0)" : "";
        result.chapters[0].markdown = `## 基本概念与适用条件${time}\n\n先理解条件判断，再观察循环体中的变量如何变化。\n\n### 关键步骤${time}\n\n1. 初始化变量。\n2. 判断条件并更新变量。\n\n## 示例与边界${time}\n\n保留例题中的关键过程及必要代码。\n\n\`\`\`python\nwhile ready:\n    update()\n\`\`\``;
        result.chapters.push({ ...result.chapters[0], chapter_id: style === "concise" ? "S2" : "C2",
          title: "后续章节", markdown: `## 后续小节${time}\n\n核对边界条件。` });
        result.total_segments = result.completed_segments = 2;
        await route.fulfill({ response, json: result });
      });
    }
    await page.goto(`/#summary/${file.id}`);
    const root = page.locator(video ? "#video-notes" : "#document-notes");
    const typography = (element: Element) => {
      const style = getComputedStyle(element);
      return { size: style.fontSize, weight: style.fontWeight, lineHeight: style.lineHeight,
        marginBottom: style.marginBottom, color: style.color };
    };
    const controlStyles = (el: Element) => [".time-button", ".note-mark-button"].map(selector => {
      const button = el.querySelector(selector)!;
      const css = getComputedStyle(button);
      return [css.fontSize, css.fontWeight, css.color, css.backgroundColor, css.borderRadius, css.padding,
        getComputedStyle(button, "::before").borderLeftWidth];
    });
    for (const width of [1280, 375]) {
      await page.setViewportSize({ width, height: 871 });
      for (const theme of ["light", "dark"]) {
        await page.locator("html").evaluate((el, value) => el.setAttribute("data-theme", value), theme);
        await page.getByRole("button", { name: "版本与导出" }).click();
        await page.getByRole("button", { name: "最新笔记", exact: true }).click();
        await expect(root).toHaveAttribute("data-note-style", "detailed");
        await expect(root.locator(".note-markdown h2").first()).toBeVisible();
        // Compare resting controls, not the button underneath the version popover when it closes.
        await page.mouse.move(0, 0);
        const detailControls = video ? await root.locator(".summary-section > .chapter-meta").first().evaluate(controlStyles) : null;
        const chapter = await root.locator(".summary-section > .note-heading > h3").first().evaluate(typography);
        const subtopic = await root.locator(".note-markdown h2").first().evaluate(typography);
        const lowerHeading = await root.locator(".note-markdown h3").first().evaluate(typography);
        const title = await root.locator(".overview h3").first().evaluate(typography);
        const paragraph = await root.locator(".note-markdown p").first().evaluate(typography);
        expect(paragraph.size).toBe("17px");
        expect(parseFloat(paragraph.lineHeight)).toBeCloseTo(17 * 1.9);
        const levels = [title, chapter, subtopic, lowerHeading, paragraph].map(item => parseFloat(item.size));
        for (let i = 1; i < levels.length; i++) expect(levels[i - 1]).toBeGreaterThan(levels[i]);
        await page.getByRole("button", { name: "版本与导出" }).click();
        await page.getByRole("button", { name: "上一份笔记", exact: true }).click();
        await expect(root).toHaveAttribute("data-note-style", "concise");
        await expect(root.locator(".note-markdown h2")).toHaveCount(3);
        expect(await root.locator(".summary-section > .note-heading > h3").first().evaluate(typography)).toEqual(chapter);
        expect(await root.locator(".note-markdown h2").first().evaluate(typography)).toEqual(
          video ? { ...subtopic, size: lowerHeading.size, lineHeight: lowerHeading.lineHeight, marginBottom: "0px" } : subtopic,
        );
        expect(await root.locator(".note-markdown h3").first().evaluate(typography)).toEqual(lowerHeading);
        expect(await root.locator(".note-title").evaluate(typography)).toEqual(title);
        expect(await root.locator(".note-markdown p").first().evaluate(typography)).toEqual(paragraph);
        await expect(root.locator(".note-markdown .note-heading").nth(1)).toHaveCSS("border-top-width", video ? "0px" : "3px");
        await expect(root.locator(".overview")).toHaveCount(0);
        await expect(page.locator(".chapter-mark")).toHaveCount(2);
        if (video) {
          await expect(root.locator(".cite-button")).toHaveCount(0);
          const row = root.locator(".video-heading-row").first();
          await page.mouse.move(0, 0);
          await expect.poll(() => row.evaluate(controlStyles)).toEqual(detailControls);
          const bounds = await row.evaluate(el => {
            const heading = el.querySelector("h2")!.getBoundingClientRect();
            const time = el.querySelector(".time-button")!.getBoundingClientRect();
            const star = el.querySelector(".note-mark-button")!.getBoundingClientRect();
            return { beside: time.left >= heading.right - 1, below: time.top >= heading.bottom - 1,
              group: star.left >= time.right - 1 && Math.abs(star.y + star.height / 2 - time.y - time.height / 2) < 2,
              rightGap: el.getBoundingClientRect().right - star.right };
          });
          expect(bounds.group).toBe(true);
          if (width > 980) {
            expect(bounds.beside).toBe(true);
            expect(Math.abs(bounds.rightGap)).toBeLessThan(2);
            const lower = root.locator(".video-heading-row").filter({ has: page.locator("h3") }).first();
            expect(await lower.evaluate(el => Math.abs(el.querySelector("h3")!.getBoundingClientRect().top
              - el.querySelector(".time-button")!.getBoundingClientRect().top))).toBeLessThan(2);
          } else expect(bounds.below).toBe(true);
        }
        await expect(root.locator(".note-markdown code")).toContainText("while ready:");
        await expect(root.locator(".note-code-block pre")).toHaveCSS("font-size", "16px");
        await expect(root.locator(".note-code-toolbar")).toHaveCSS("font-size", "14px");
        await expect(page.locator(".note-version-actions button").first()).toHaveCSS("font-size", "14px");
        const alignment = await root.evaluate(el => {
          const title = el.querySelector(".note-title")!.getBoundingClientRect();
          const body = el.querySelector(".markdown-content > p")!.getBoundingClientRect();
          return Math.abs(title.left - body.left);
        });
        expect(alignment).toBeLessThan(1);
        expect(await page.locator("body").evaluate(el => el.scrollWidth <= innerWidth)).toBe(true);
        await root.scrollIntoViewIfNeeded();
        await root.screenshot({ path: test.info().outputPath(`reading-${kind}-${width}-${theme}.png`), animations: "disabled" });
      }
    }
  });
  test(`${kind}笔记解析中文加粗并保留 Markdown 符号`, async ({ page, request }) => {
    const video = kind === "video";
    const files = video ? "videos" : "documents";
    const tasks = video ? "tasks" : "document-tasks";
    const analyses = video ? "analyses" : "document-analyses";
    const uploaded = await request.post(`/api/v1/${files}`, { multipart: { file: {
      name: video ? "波浪号保留.mp4" : "波浪号保留.txt", mimeType: video ? "video/mp4" : "text/plain",
      buffer: video ? Buffer.concat([readFileSync(join(process.env.E2E_MEDIA_DIR!, "sample-vp9.mp4")), Buffer.from(test.info().project.name)])
        : Buffer.from(`保留引语中的语气符号。${test.info().project.name}`),
    } } });
    expect(uploaded.ok()).toBe(true);
    const file = await uploaded.json();
    const created = await (await request.post(`/api/v1/${files}/${file.id}/analyses`, { data: { note_style: "detailed" } })).json();
    await expect.poll(async () => (await (await request.get(`/api/v1/${tasks}/${created.task_id}`)).json()).status,
      { timeout: 30000 }).toBe("succeeded");
    const emphasisCases = [
      { name: "饭团（DeepSeek）", suffix: "以生活条件劝退。" },
      { name: "橙子（KIMI）", suffix: "用三个现实问题引导。" },
      { name: "Claude（橙子）", suffix: "指出“你要拍的内容是让你妈上班，然后你拿去赚钱”" },
      { name: "GPT", suffix: "以现实问题引导。" },
    ];
    await page.route(`**/api/v1/${analyses}/${created.task_id}`, async route => {
      const response = await route.fetch();
      const result = await response.json();
      result.chapters[0].markdown = [
        ...emphasisCases.map(({ name, suffix }) => `**${name}**${suffix}`),
        String.raw`转义星号：\*\*Claude（橙子）\*\*指出。`,
        "行内星号：`**Claude（橙子）**指出`。",
        "公式：$x^2$。",
        "引语：“哦~你在担心我啊。哦~”。",
        String.raw`转义：“哦\~你在担心我啊。哦\~”。`,
        "代码：`哦~你在担心我啊。哦~`。",
        "~~应划掉的文字~~",
        "| 原文 |\n| --- |\n| 哦~你在担心我啊。哦~ |",
        "```text\n哦~你在担心我啊。哦~\n**Claude（橙子）**指出\n```",
      ].join("\n\n");
      await route.fulfill({ response, json: result });
    });
    await page.goto(`/#summary/${file.id}`);
    const body = page.locator(video ? "#video-notes .note-markdown" : "#document-notes .note-markdown").first();
    await expect(body.locator("strong")).toHaveText(emphasisCases.map(({ name }) => name));
    await expect(body.locator("p:has(> strong)")).toHaveText(emphasisCases.map(({ name, suffix }) => name + suffix));
    await expect(body.getByText("转义星号：**Claude（橙子）**指出。", { exact: true })).toBeVisible();
    await expect(body.locator("p code")).toHaveText(["**Claude（橙子）**指出", "哦~你在担心我啊。哦~"]);
    await expect(body.locator(".katex annotation")).toHaveText("x^2");
    await expect(body.locator("p").filter({ hasText: "引语：" })).toHaveText("引语：“哦~你在担心我啊。哦~”。");
    await expect(body.locator("p").filter({ hasText: "转义：" })).toHaveText("转义：“哦~你在担心我啊。哦~”。");
    await expect(body.locator("p").filter({ hasText: "代码：" })).toHaveText("代码：哦~你在担心我啊。哦~。");
    await expect(body.locator("del")).toHaveText(["应划掉的文字"]);
    await expect(body.locator("table td")).toHaveText("哦~你在担心我啊。哦~");
    await expect(body.locator("pre code")).toContainText("哦~你在担心我啊。哦~");
    await expect(body.locator("pre code")).toContainText("**Claude（橙子）**指出");
  });
}

test("风格默认值与补充要求可保存，简洁模式也可设置各阶段输出上限", async ({ page, request }) => {
  await page.goto("/#settings");
  await page.getByRole("tab", { name: "笔记风格", exact: true }).click();
  await expect(page.getByRole("radio", { name: "详尽", exact: true })).toBeChecked();
  await page.getByText("高级生成设置", { exact: true }).click();
  await page.getByLabel("正文合批预算（字符）", { exact: true }).fill("12000");
  await page.getByRole("radio", { name: "简洁", exact: true }).check();
  const prompt = page.getByLabel("笔记补充要求（选填）");
  await prompt.fill("突出重点");
  await expect(prompt).toHaveAccessibleDescription("留空使用默认规则。补充要求可调整笔记的组织和讲解方式。");
  await page.getByRole("button", { name: "清空补充要求", exact: true }).click();
  await expect(page.getByRole("radio", { name: "简洁", exact: true })).toBeChecked();
  const save = page.getByRole("button", { name: "保存笔记风格", exact: true });
  await expect(save).toHaveAccessibleDescription("笔记风格和补充要求在下次生成笔记时生效。调整思维导图上限后，可直接重试导图。");
  await save.click();
  await expect.poll(async () => (await (await request.get("/api/v1/settings/note-style")).json()).note_style).toBe("concise");
  await screenshots(page, "style");
  expect(await page.getByRole("dialog", { name: "设置", exact: true }).evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  await page.reload();
  await page.getByRole("tab", { name: "笔记风格", exact: true }).click();
  await expect(page.getByRole("radio", { name: "简洁", exact: true })).toBeChecked();
  const advanced = page.getByText("高级生成设置", { exact: true });
  await advanced.click();
  const generation = page.locator("details").filter({ has: advanced });
  const inputBudget = generation.getByLabel("生成输入预算（字符）", { exact: true });
  await expect(inputBudget).toHaveCount(1);
  await expect(generation.getByLabel("大纲规划预算（字符）", { exact: true })).toHaveCount(0);
  await expect(generation.getByLabel("正文合批预算（字符）", { exact: true })).toHaveCount(0);
  await expect(generation.getByRole("spinbutton").nth(1)).toHaveAccessibleName("章节规划输出上限");
  const outputBudget = generation.getByRole("group", { name: "各阶段输出上限（Token）", exact: true });
  await expect(outputBudget.getByRole("spinbutton")).toHaveCount(7);
  await expect(outputBudget.getByLabel("思维导图输出上限", { exact: true })).toHaveValue("32768");
  const overviewOutput = outputBudget.getByLabel("整体概览输出上限", { exact: true });
  await inputBudget.fill("18000");
  await overviewOutput.fill("8000");
  await save.click();
  await expect.poll(async () => (await (await request.get("/api/v1/settings/note-style")).json())).toMatchObject({
    note_style: "concise", input_text_limit: 18000, video_body_input_text_limit: 12000,
    output_tokens: { ...noteGenerationBudgets.output_tokens, overview: 8000 },
  });
  await page.getByRole("radio", { name: "详尽", exact: true }).check();
  await expect(page.getByLabel("正文合批预算（字符）", { exact: true })).toHaveValue("12000");
  await expect(overviewOutput).toHaveValue("8000");
});

test("文档本次简洁覆盖、短文下载与详尽版本切换", async ({ page, request }) => {
  const upload = await request.post("/api/v1/documents", { multipart: { file: { name: `风格课程-${test.info().project.name}.txt`,
    mimeType: "text/plain", buffer: Buffer.from(`概念需要满足适用条件。\n\n首先理解原理，再核对边界。\n测试组：${test.info().project.name}`) } } });
  const doc = await upload.json();
  await page.goto(`/#summary/${doc.id}`);
  await page.getByRole("button", { name: "生成笔记", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: /^(重新)?生成笔记$/ });
  await expect(dialog.getByRole("radio", { name: "详尽笔记" })).toBeChecked();
  await dialog.getByRole("radio", { name: "简洁笔记" }).check();
  await expect(dialog.getByText(/预计 1 段/)).toBeVisible();
  const created = page.waitForResponse(r => r.url().endsWith(`/documents/${doc.id}/analyses`) && r.request().method() === "POST");
  await dialog.getByRole("button", { name: "生成笔记", exact: true }).click();
  const { task_id } = await (await created).json();
  await expect(page.locator("#document-notes .note-markdown")).toContainText("主要结论");
  await expect(page.locator("#document-notes").getByRole("heading", { name: "简洁文档重点", exact: true })).toHaveCount(1);
  await expect(page.locator(".chapter-navigator")).toHaveCount(1);
  await expect(page.locator("#document-notes .document-source-jump").first()).toHaveText("查看原文");
  await expect(page.locator("#document-notes .document-sources")).toHaveCount(0);
  const md = await request.get(`/api/v1/document-analyses/${task_id}/notes?format=md`);
  expect((await md.text()).split("简洁文档重点").length - 1).toBe(1);
  expect((await (await request.get("/api/v1/settings/note-style")).json()).note_style).toBe("detailed");
  await page.locator("#document-notes").scrollIntoViewIfNeeded();
  await screenshots(page, "concise-document");
  const detailed = await (await request.post(`/api/v1/documents/${doc.id}/analyses`, { data: { note_style: "detailed" } })).json();
  await expect.poll(async () => (await (await request.get(`/api/v1/document-tasks/${detailed.task_id}`)).json()).status).toBe("succeeded");
  await page.reload();
  await expect(page.locator("#document-notes .overview h3")).toHaveText("文档主题总结");
  await expect(page.locator("#document-notes .document-sources")).toHaveCount(0);
  await expect(page.locator("#document-notes .document-source-label").first()).toContainText("来源：");
  await page.getByRole("button", { name: "原文", exact: true }).click();
  await expect(page.locator(".document-unit").first()).toContainText("适用条件");
  await page.getByRole("button", { name: "版本与导出" }).click();
  await page.getByRole("button", { name: "上一份笔记", exact: true }).click();
  await expect(page.locator("#document-notes .note-markdown")).toContainText("主要结论");
  await expect(page.locator("#document-notes .overview")).toHaveCount(0);
  await expect(page.locator("#document-notes .document-source-jump").first()).toHaveText("查看原文");
  await expect(page.locator("#document-notes .document-sources")).toHaveCount(0);
});

test("简洁视频隐藏依据，正文时间支持点击和键盘，详尽版本保留依据", async ({ page, request }) => {
  const raw = Buffer.concat([readFileSync(process.env.E2E_VIDEO_PATH!), Buffer.from(`note-styles-${test.info().project.name}`)]);
  const uploaded = await request.post("/api/v1/videos", { multipart: { file: { name: "风格视频.mp4", mimeType: "video/mp4", buffer: raw } } });
  const video = await uploaded.json();
  await page.goto(`/#summary/${video.id}`);
  await page.getByRole("button", { name: "开始处理", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "生成笔记" });
  await expect(dialog.getByRole("radio", { name: "详尽笔记" })).toBeChecked();
  await dialog.getByRole("radio", { name: "简洁笔记" }).check();
  // 时间跳转只需语音定位，不必等 120 帧带人工延时的模拟 OCR。
  await dialog.getByRole("checkbox", { name: "识别画面文字（OCR）" }).uncheck();
  const created = page.waitForResponse(r => r.url().endsWith(`/videos/${video.id}/analyses`) && r.request().method() === "POST");
  await dialog.getByRole("button", { name: "生成笔记", exact: true }).click();
  const { task_id } = await (await created).json();
  await expect(page.locator("#video-notes .note-markdown")).toContainText("核心结论", { timeout: 45000 });
  await expect(page.locator("#video-notes").getByRole("heading", { name: "简洁笔记重点", exact: true })).toHaveCount(1);
  await expect(page.locator("#video-notes .video-overview")).toHaveCount(0);
  await expect(page.locator("#video-notes .cite-button")).toHaveCount(0);
  await expect(page.locator("#video-notes .evidence-table")).toHaveCount(0);
  const time = page.locator("#video-notes .video-heading-row").getByRole("button", { name: "00:00", exact: true });
  await expect(time).toHaveText("00:00");
  await expect(page.locator("#video-notes .summary-section > .chapter-meta")).toHaveCount(0);
  await expect(page.locator('#video-notes .note-markdown p a[href^="#video-time-"]')).toHaveCount(0);
  const player = page.locator("video");
  await expect.poll(() => player.evaluate((el: HTMLVideoElement) => el.readyState)).toBeGreaterThanOrEqual(1);
  await player.evaluate((el: HTMLVideoElement) => { el.pause(); el.currentTime = 1; });
  const url = page.url();
  await time.click();
  await expect.poll(() => player.evaluate((el: HTMLVideoElement) => el.currentTime)).toBeLessThan(0.1);
  expect(page.url()).toBe(url);
  await player.evaluate((el: HTMLVideoElement) => { el.currentTime = 1; });
  await time.focus();
  await page.keyboard.press("Enter");
  await expect.poll(() => player.evaluate((el: HTMLVideoElement) => el.currentTime)).toBeLessThan(0.1);
  await page.locator("#video-notes").scrollIntoViewIfNeeded();
  await screenshots(page, "concise-video-time");
  const result = await (await request.get(`/api/v1/analyses/${task_id}`)).json();
  expect(result.note_style).toBe("concise");
  expect(result.chapters[0].evidence_spans.length).toBeGreaterThan(0);
  expect(result.chapters[0].markdown).toContain("[00:00](#video-time-0)");
  for (const format of ["txt", "md"]) {
    const text = await (await request.get(`/api/v1/analyses/${task_id}/notes?format=${format}`)).text();
    expect(text).toContain("00:00");
    expect(text).not.toContain("#source-");
    expect(text).not.toContain("#video-time-");
  }
  await page.route(`**/api/v1/analyses/${task_id}`, async route => {
    const response = await route.fetch();
    const value = await response.json();
    value.chapters[0].markdown = "## 后讲的主题 **[00:01](#video-time-1.25)**\n\n解释概念，[核对例子](#video-time-0.75)。\n\n## 先讲的主题 [00:00](#video-time-0.25)\n\n核对边界。";
    await route.fulfill({ response, json: value });
  });
  await page.reload();
  const bodyTimes = page.locator("#video-notes .video-heading-row .time-button");
  await expect(bodyTimes).toHaveText(["00:01", "00:00"]);
  await bodyTimes.first().click();
  await expect.poll(() => player.evaluate((el: HTMLVideoElement) => el.currentTime)).toBeCloseTo(1.25, 2);
  await bodyTimes.nth(1).click();
  await expect.poll(() => player.evaluate((el: HTMLVideoElement) => el.currentTime)).toBeCloseTo(0.25, 2);
  await expect(page.locator("#video-notes .video-heading-row h2")).toHaveText(["后讲的主题", "先讲的主题"]);
  await page.locator("#video-notes p").getByRole("link", { name: "核对例子" }).press("Enter");
  await expect.poll(() => player.evaluate((el: HTMLVideoElement) => el.currentTime)).toBeCloseTo(0.75, 2);
  expect(page.url()).toBe(url);
  await page.unroute(`**/api/v1/analyses/${task_id}`);
  const detailed = await (await request.post(`/api/v1/videos/${video.id}/analyses`, { data: { note_style: "detailed", ocr_enabled: false } })).json();
  await expect.poll(async () => (await (await request.get(`/api/v1/tasks/${detailed.task_id}`)).json()).status).toBe("succeeded");
  await page.reload();
  await expect(page.locator("#video-notes .note-subheading")).toHaveCount(0);
  await expect(page.locator("#video-notes .cite-button")).toHaveText("查看本章依据");
  await page.locator("#video-notes .cite-button").click();
  await expect(page.locator("#video-notes")).toContainText("收起本章依据");
  await page.getByRole("button", { name: "版本与导出" }).click();
  await page.getByRole("button", { name: "上一份笔记", exact: true }).click();
  await expect(page.locator("#video-notes .cite-button")).toHaveCount(0);
  await expect(page.locator("#video-notes .note-markdown").getByRole("button", { name: "00:00", exact: true })).toHaveCount(1);
});

test("文档来源超出一行才可展开，宽窄屏切换不丢完整来源", async ({ page, request }) => {
  const uploaded = await request.post("/api/v1/documents", { multipart: { file: { name: "来源显示.txt",
    mimeType: "text/plain", buffer: Buffer.from(`来源显示 ${test.info().project.name}`) } } });
  const doc = await uploaded.json();
  const created = await (await request.post(`/api/v1/documents/${doc.id}/analyses`, { data: { note_style: "concise" } })).json();
  await expect.poll(async () => (await (await request.get(`/api/v1/document-tasks/${created.task_id}`)).json()).status).toBe("succeeded");
  await page.route(`**/api/v1/document-analyses/${created.task_id}`, async route => {
    const response = await route.fetch();
    const result = await response.json();
    const chapter = result.chapters[0];
    result.chapters = [
      { ...chapter, source_labels: Array.from({ length: 43 }, (_, i) => `幻灯片 ${i + 1}`) },
      { ...chapter, chapter_id: "S2", title: "短来源", source_labels: ["幻灯片 1"] },
      { ...chapter, chapter_id: "S3", title: "自适应来源", source_labels: Array.from({ length: 6 }, (_, i) => `幻灯片 ${i + 1}`) },
    ];
    result.total_segments = result.completed_segments = 3;
    await route.fulfill({ response, json: result });
  });
  await page.goto(`/#summary/${doc.id}`);
  const summaries = page.locator(".document-source-summary");
  const long = summaries.nth(0), short = summaries.nth(1), responsive = summaries.nth(2);
  await expect(long.getByRole("button", { name: "展开来源" })).toBeVisible();
  await expect(short.getByRole("button")).toHaveCount(0);
  await long.getByRole("button", { name: "展开来源" }).focus();
  await page.keyboard.press("Space");
  await expect(long.getByRole("button", { name: "收起来源" })).toHaveAttribute("aria-expanded", "true");
  expect(await long.locator("p").evaluate(el => el.clientHeight > Number.parseFloat(getComputedStyle(el).lineHeight) * 2)).toBe(true);
  await expect(long.locator("p")).toContainText("幻灯片 43");
  await long.getByRole("button", { name: "收起来源" }).click();
  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 871 });
    await expect(responsive.getByRole("button")).toHaveCount(width === 375 ? 1 : 0);
    for (const theme of ["light", "dark"]) {
      await page.locator("html").evaluate((el, value) => el.setAttribute("data-theme", value), theme);
      await long.scrollIntoViewIfNeeded();
      expect(await long.locator("p").evaluate(el => el.clientHeight <= Number.parseFloat(getComputedStyle(el).lineHeight) + 1)).toBe(true);
      expect(await page.locator("body").evaluate(el => el.scrollWidth <= window.innerWidth)).toBe(true);
      await page.screenshot({ path: test.info().outputPath(`source-collapsed-${width}-${theme}.png`), animations: "disabled" });
    }
  }
});

test("已提取文档共用风格卡与资料卡，五种宽度的亮暗主题均保留操作入口", async ({ page, request }) => {
  const uploaded = await request.post("/api/v1/documents", { multipart: { file: { name: "表单显示.txt",
    mimeType: "text/plain", buffer: Buffer.from(`表单显示 ${test.info().project.name}`) } } });
  const doc = await uploaded.json();
  await page.goto(`/#summary/${doc.id}`);
  await page.getByRole("button", { name: "生成笔记", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "生成笔记", exact: true });
  await expect(dialog.getByRole("radio")).toHaveCount(2);
  await expect(dialog.getByLabel("OCR 模型")).toHaveCount(0);
  await expect(dialog.getByRole("region", { name: "资料信息" })).toContainText("表单显示.txt");
  const start = dialog.getByRole("button", { name: "生成笔记", exact: true });
  await expect(start).toBeEnabled();
  for (const width of [320, 375, 598, 887, 1280]) {
    await page.setViewportSize({ width, height: width < 600 ? 568 : 871 });
    for (const theme of ["light", "dark"]) {
      await page.locator("html").evaluate((el, value) => el.setAttribute("data-theme", value), theme);
      await expect(start).toBeInViewport({ ratio: 1 });
      expect(await dialog.locator(".generation-body").evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
      await page.screenshot({ path: test.info().outputPath(`document-setup-${width}-${theme}.png`), animations: "disabled" });
    }
  }
  await dialog.getByRole("button", { name: "取消", exact: true }).click();
});
