import { test, expect } from "@playwright/test";
import { readFileSync } from "node:fs";
import { randomUUID } from "node:crypto";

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
  await page.reload();
  await expect(figures).toHaveCount(2);
  expect(post).toEqual([]);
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
