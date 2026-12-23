import { test, expect } from "@playwright/test";
import { readFileSync } from "node:fs";
import { randomUUID } from "node:crypto";
import type { DocumentFile } from "../src/types";

test("文档导入、生成及阅读：解释图锚定原段，比较与分步本地切换", async ({ page, request }) => {
  expect((await (await request.get("/__test__/identity")).json()).fake_services_used).toBe(true);
  expect((await request.put("/api/v1/settings/model", { data: { token: "test-only", stream: false } })).ok()).toBe(true);
  const fixture = JSON.parse(readFileSync("../backend/tests/fixtures/inline-visual-note.json", "utf8"));
  const name = "e2e-inline-visual-" + randomUUID() + ".txt";
  const source = fixture.visuals.map((v: {evidence:string}) => v.evidence).join(" ");
  await page.goto("/#summary");
  await page.getByLabel("选择本地文件", { exact: true }).setInputFiles({ name, mimeType: "text/plain", buffer: Buffer.from(source) });
  await page.getByRole("button", { name: "开始处理", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "生成笔记" });
  await dialog.getByRole("radio", { name: "简洁笔记" }).check();
  await dialog.getByRole("button", { name: "生成笔记", exact: true }).click();

  const figures = page.locator("#document-notes .note-markdown figure.inline-visual");
  await expect(figures).toHaveCount(2, { timeout: 25000 });
  for (let i = 0; i < 2; i++) {
    const previous = await figures.nth(i).evaluate(el => el.previousElementSibling?.textContent);
    expect(previous).toContain(fixture.visuals[i].anchor);
  }
  await expect(figures.first().locator("path[data-edge='0-0']")).toHaveCount(2);
  const steps = figures.nth(1);
  const post: string[] = [];
  page.on("request", req => { if (req.method() === "POST") post.push(req.url()); });
  await expect(steps.getByRole("button", { name: "第 1 步" })).toHaveAttribute("aria-pressed", "true");
  await expect(steps.locator(".inline-visual-takeaway")).toContainText("p、s");
  await expect(steps.locator('[data-track="2"] [data-node="2"].is-detached')).toHaveCount(1);
  await expect(steps.locator('[data-track="1"] [data-node="2"].is-detached')).toHaveCount(0);
  await steps.getByRole("button", { name: "初始状态" }).click();
  await expect(steps.locator(".inline-visual-node.is-detached")).toHaveCount(0);
  await expect(steps.locator(".inline-visual-state").first()).toContainText("r（未画出指向）");
  await expect(steps.locator(".inline-visual-takeaway")).toContainText("当前各组的指向一致");
  await expect(steps.locator("[data-edge='0-2']")).toHaveCount(2);
  await steps.getByRole("button", { name: "初始状态" }).press("End");
  await expect(steps.getByRole("button", { name: "第 2 步" })).toBeFocused();
  await expect(steps.locator("[data-edge='1-1']")).toHaveCount(1);
  await expect(steps.locator("[data-edge='1-2']")).toHaveCount(1);
  await steps.locator("summary").click();
  await expect(steps.locator("details[open]")).toContainText(fixture.visuals[1].evidence);
  await steps.getByRole("button", { name: "第 1 步" }).click();
  await steps.locator("summary").click();
  await steps.screenshot({path: test.info().outputPath("reader-steps.png")});
  await figures.first().evaluate(el => el.scrollIntoView({ block: "center", behavior: "instant" }));
  await figures.first().screenshot({path: test.info().outputPath("reader-compare.png"), animations: "disabled"});
  await page.setViewportSize({ width: 375, height: 812 });
  await expect(page.locator(".sidebar")).toBeHidden();
  await expect(steps.getByRole("button", { name: "初始状态" })).toBeVisible();
  expect(await steps.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  for (const drawing of await steps.locator(".inline-visual-drawing").all()) {
    expect(await drawing.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  }
  // A taller screenshot captures both stacked panels without the sticky reader toolbar obscuring the card.
  await page.setViewportSize({ width: 375, height: 1050 });
  await steps.evaluate(el => el.scrollIntoView({ block: "center", behavior: "instant" }));
  await steps.screenshot({path: test.info().outputPath("reader-steps-mobile.png"), animations: "disabled"});
  await page.setViewportSize({ width: 375, height: 812 });
  // Another running file causes the real library poll to re-render this open note.
  let backgroundTitle = "后台任务";
  const backgroundId = randomUUID();
  const noteFileId = new URL(page.url()).hash.split("/")[1];
  await page.route("**/api/v1/documents", async route => {
    const response = await route.fetch();
    const documents: DocumentFile[] = await response.json();
    const current = documents.find(file => file.id === noteFileId)!;
    await route.fulfill({ response, json: [...documents, {
      ...current, id: backgroundId, note_title: backgroundTitle,
      latest_task: { ...current.latest_task, id: backgroundId, document_id: backgroundId, status: "running" },
    }] });
  });
  await page.reload();
  await expect(figures).toHaveCount(2);
  const second = steps.getByRole("button", { name: "第 2 步" });
  await second.click();
  await steps.locator("summary").click();
  backgroundTitle = "后台任务已更新";
  // Wait for a post-click poll to be committed to the DOM, not an arbitrary sleep.
  await expect(page.locator(".sidebar")).toContainText(backgroundTitle);
  await expect(second).toHaveAttribute("aria-pressed", "true");
  await expect(steps.locator('[data-track="1"] [data-edge="1-2"]')).toHaveCount(1);
  await expect(steps.locator('[data-track="2"] [data-edge="1-1"]')).toHaveCount(1);
  await expect(steps.locator("details[open]")).toContainText(fixture.visuals[1].evidence);
  await page.unroute("**/api/v1/documents");
  expect(post).toEqual([]);

  // Reproduce model-generated asymmetric titles and reciprocal endpoints,
  // including the preserved full subject label in each orientation.
  const longSteps = {
    ...fixture.visuals[1],
    tracks: fixture.visuals[1].tracks.map((track: any, i: number) => ({
      ...track,
      label: i ? "颠倒：先 p.next=s，再 s.next=p.next" : "先 s.next=p.next，再 p.next=s",
    })),
  };
  const reciprocal = {
    ...fixture.visuals[0],
    cases: [
      { label: "化学势差驱动渗透", subject: "纯水侧的水分子", target: "稀溶液侧", relation: "渗透到" },
      { label: "外加压力大于渗透压", subject: "稀溶液侧的水分子", target: "纯水侧", relation: "反渗透到" },
    ],
  };
  const exact = {...reciprocal, cases: [
    { label: "第一组", subject: "A", target: "B", relation: "连接" },
    { label: "第二组", subject: "B", target: "A", relation: "连接" },
  ]};
  const unrelated = {...reciprocal, cases: [
    reciprocal.cases[0], {...reciprocal.cases[1], subject: "稀溶液侧的其他物质"},
  ]};
  const replay = (env: string, kind: string, fallback: any) => {
    const file = process.env[env];
    if (!file) return fallback;
    const result = JSON.parse(readFileSync(file, "utf8"));
    const visual = result.chapters.flatMap((chapter: any) => chapter.visuals || []).find((v: any) => v.kind === kind);
    expect(visual).toBeTruthy();
    return visual;
  };
  const replayed = [
    replay("E2E_INLINE_REAL_STEPS", "steps", longSteps),
    replay("E2E_INLINE_REAL_COMPARE", "compare", reciprocal),
    exact, unrelated, fixture.visuals[0],
  ].map((visual, i) => ({...visual, anchor: `关系图验证位置 ${i}`}));
  await page.route(/\/api\/v1\/document-analyses\/[^/?]+$/, async route => {
    const response = await route.fetch();
    const result = await response.json();
    result.chapters[0].markdown = replayed.map(v => v.anchor).join("\n\n");
    result.chapters[0].visuals = replayed;
    await route.fulfill({response, json: result});
  });
  await page.setViewportSize({width: 1280, height: 1000});
  await page.reload();
  await expect(figures).toHaveCount(5);
  const aligned = figures.nth(0);
  await aligned.getByRole("button", {name: "第 2 步"}).click();
  const rowOffsets = await aligned.evaluate(el => {
    const panels = [...el.querySelectorAll(".inline-visual-panel")];
    return [".inline-visual-operation", ".inline-visual-drawing", ".inline-visual-state", '[data-node="0"] rect']
      .map(selector => Math.abs(panels[0].querySelector(selector)!.getBoundingClientRect().y -
        panels[1].querySelector(selector)!.getBoundingClientRect().y));
  });
  expect(Math.max(...rowOffsets)).toBeLessThanOrEqual(1);
  await aligned.evaluate(el => el.scrollIntoView({block: "center", behavior: "instant"}));
  await aligned.screenshot({path:test.info().outputPath("reader-steps-aligned.png"), animations:"disabled"});

  for (const index of [1, 2]) {
    const figure = figures.nth(index);
    await expect(figure.locator(".inline-visual-panel").first().locator('[data-edge="0-1"]')).toHaveCount(1);
    const reverse = figure.locator(".inline-visual-panel").nth(1).locator('[data-edge="1-0"]');
    await expect(reverse).toHaveCount(1);
    const direction = await reverse.evaluate(el => {
      const path = el as SVGPathElement;
      const first = path.getPointAtLength(0);
      const last = path.getPointAtLength(path.getTotalLength());
      return {dx:last.x-first.x, dy:last.y-first.y};
    });
    expect(direction.dx).toBeLessThan(0);
    expect(direction.dy).toBe(0);
    await expect(figure.locator(".inline-visual-panel").nth(1).locator('[data-node="0"]')).toContainText(replayed[index].cases[1].target);
    await expect(figure.locator(".inline-visual-panel").nth(1).locator('[data-node="1"]')).toContainText(replayed[index].cases[1].subject);
  }
  await expect(figures.nth(3).locator('[data-edge="0-1"]')).toHaveCount(2);
  await expect(figures.nth(4).locator('[data-edge="0-0"]')).toHaveCount(2);
  await figures.nth(1).evaluate(el => el.scrollIntoView({block:"center", behavior:"instant"}));
  await figures.nth(1).screenshot({path:test.info().outputPath("reader-reciprocal.png"), animations:"disabled"});
  await page.setViewportSize({width:375, height:1050});
  await expect(page.locator(".sidebar")).toBeHidden();
  expect(await aligned.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  await aligned.evaluate(el => el.scrollIntoView({block:"center", behavior:"instant"}));
  await aligned.screenshot({path:test.info().outputPath("reader-steps-aligned-mobile.png"), animations:"disabled"});
});

test("现有视频版本保持纯文本；带图版本保留回看时间与段落", async ({ page, request }) => {
  expect((await (await request.get("/__test__/identity")).json()).fake_services_used).toBe(true);
  expect((await request.put("/api/v1/settings/model", { data: { token: "test-only", stream: false } })).ok()).toBe(true);
  const fixture = JSON.parse(readFileSync("../backend/tests/fixtures/inline-visual-note.json", "utf8"));
  const response = await request.post("/api/v1/videos", { multipart: { file: {
    name: "讲解图视频.mp4", mimeType: "video/mp4",
    buffer: Buffer.concat([readFileSync(process.env.E2E_VIDEO_PATH!), Buffer.from(randomUUID())]),
  } } });
  expect(response.status()).toBe(201);
  const video = await response.json();
  const created = await request.post(`/api/v1/videos/${video.id}/analyses`, { data: { note_style: "concise", ocr_enabled: false } });
  expect(created.status()).toBe(202);
  const { task_id } = await created.json();
  await expect.poll(async () => (await (await request.get(`/api/v1/tasks/${task_id}`)).json()).status,
    { timeout: 30000 }).toBe("succeeded");
  await page.goto(`/#summary/${video.id}`);
  const body = page.locator("#video-notes .note-markdown").first();
  await expect(body).toBeVisible();
  await expect(body.locator("figure")).toHaveCount(0);
  // Isolate the video reader from the document e2e generation: replay a saved chapter with one diagram.
  await page.route(`**/api/v1/analyses/${task_id}`, async route => {
    const response = await route.fetch();
    const result = await response.json();
    result.chapters[0].markdown += "\n\n" + fixture.visuals[0].anchor;
    result.chapters[0].visuals = [fixture.visuals[0], {...fixture.visuals[1], anchor:"不存在的段落位置"}];
    await route.fulfill({ response, json: result });
  });
  await page.reload();
  await expect(body.locator(".inline-visual")).toHaveCount(1);
  await expect(body.locator("[data-edge='0-0']")).toHaveCount(2);
  await body.locator(".time-button").first().click();
  await expect(body.locator(".inline-visual")).toBeVisible();
});
