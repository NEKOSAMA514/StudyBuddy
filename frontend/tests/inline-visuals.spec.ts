import { test, expect } from "@playwright/test";
import { readFileSync } from "node:fs";
import { randomUUID } from "node:crypto";
import type { DocumentFile } from "../src/types";

const flow = {
  kind: "flow", question: "处理流程如何连续推进？", anchor: "流程测试锚点",
  evidence: "采集后检查，再整理并提交。", stages: ["采集", "检查", "整理", "提交"],
};
const bars = {
  kind: "bars", question: "三项耗时有什么不同？", anchor: "数值图测试锚点",
  evidence: "甲耗时 0 秒，乙耗时 1.25 秒，丙耗时 5 秒。",
  unit: "秒", series: [{label: "甲", value: 0}, {label: "乙", value: 1.25}, {label: "丙", value: 5}],
};
const graph = {
  kind: "graph", question: "数据如何分流汇总？", anchor: "分流与汇总锚点",
  evidence: "采集后分别统计和清洗，再进行汇总，汇总后重新采集。",
  nodes: ["采集", "统计", "清洗", "汇总"],
  edges: [
    { source: "采集", target: "统计", label: "分流", evidence: "采集后分别统计和清洗" },
    { source: "采集", target: "清洗", label: "分流", evidence: "采集后分别统计和清洗" },
    { source: "统计", target: "汇总", label: "合并", evidence: "再进行汇总" },
    { source: "清洗", target: "汇总", label: "合并", evidence: "再进行汇总" },
    { source: "汇总", target: "采集", label: "反馈", evidence: "汇总后重新采集" },
  ],
};
const signedBars = {
  ...bars, question: "三种数值如何比较？", anchor: "正负混合图锚点",
  evidence: "甲为 -3，乙为 0，丙为 1。", unit: "",
  series: [{label: "甲", value: -3}, {label: "乙", value: 0}, {label: "丙", value: 1}],
};
const negativeBars = {
  ...signedBars, question: "负数与零如何比较？", anchor: "纯负图锚点",
  evidence: "甲为 -3，乙为 0，丙为 -1。",
  series: [{label: "甲", value: -3}, {label: "乙", value: 0}, {label: "丙", value: -1}],
};
const hierarchy = {
  kind: "graph", question: "材料分为哪些类别与例子？", anchor: "层级分类图锚点",
  evidence: "材料分为甲类、乙类、丙类，各以 A、B、C 为例。",
  nodes: ["材料", "甲类", "乙类", "丙类", "C", "A", "B"],
  edges: ["甲类", "乙类", "丙类"].flatMap((target, i) => [
    { source: "材料", target, label: "分为", evidence: "材料分为甲类、乙类、丙类" },
    { source: target, target: ["A", "B", "C"][i], label: "例如", evidence: "各以 A、B、C 为例" },
  ]),
};
const extremeBars = {
  ...signedBars, question: "极大正负值如何比较？", anchor: "极值图锚点",
  series: [{label: "甲", value: -1e308}, {label: "乙", value: 0}, {label: "丙", value: 1e308}],
};
const numberedGraph = {
  kind: "graph", question: "如何处理较长的关系说明？", anchor: "纯编号图锚点",
  evidence: "采集需要先删除重复记录，再对缺失值进行统一标注，得到清洗结果。",
  nodes: ["采集", "清洗结果"],
  edges: [{source: "采集", target: "清洗结果", label: "先删除重复记录，再对缺失值进行统一标注", evidence: "先删除重复记录，再对缺失值进行统一标注"}],
};

async function checkGraphRelations(figure: import("@playwright/test").Locator, visual: typeof graph, collapsed: boolean) {
  const disclosure = figure.locator(".inline-visual-graph-disclosure");
  const list = figure.getByRole("list", { name: "关系说明" });
  if (collapsed) {
    await expect(disclosure).toHaveCount(1);
    await expect(disclosure).not.toHaveAttribute("open", "");
    await expect(list).toHaveCount(0);
    await expect(figure.locator(".inline-visual-evidence > summary")).toHaveCount(1);
    await disclosure.locator(":scope > summary").click();
    await expect(disclosure).toHaveAttribute("open", "");
    await expect(disclosure.locator(".inline-visual-graph-source")).toContainText(visual.evidence);
  } else {
    await expect(disclosure).toHaveCount(0);
    await expect(list).toBeVisible();
  }
  const edges = list.getByRole("listitem");
  await expect(edges).toHaveCount(visual.edges.length);
  for (let i = 0; i < visual.edges.length; i++) {
    const edge = visual.edges[i];
    await expect(edges.nth(i)).toContainText(`${edge.source} ${edge.label} → ${edge.target}`);
    await edges.nth(i).locator("summary").click();
    await expect(edges.nth(i).locator("details[open]")).toContainText(edge.evidence);
    await edges.nth(i).locator("summary").click();
  }
  if (collapsed) {
    await disclosure.locator(":scope > summary").click();
    await expect(list).toHaveCount(0);
  }
}

async function checkAdaptiveGraph(figure: import("@playwright/test").Locator) {
  await expect(figure.locator("[data-graph-node]")).toHaveCount(4);
  await expect(figure.locator("[data-graph-edge]")).toHaveCount(5);
  const nodes = figure.locator("[data-graph-node]");
  const rects = await nodes.locator("rect").evaluateAll(els => els.map(el => el.getBoundingClientRect().toJSON()));
  expect(rects[0].y).toBeLessThan(rects[1].y);
  expect(rects[1].y).toBe(rects[2].y);
  expect(rects[1].x).not.toBe(rects[2].x);
  expect(rects[1].y).toBeLessThan(rects[3].y);
  await checkGraphRelations(figure, graph, true);
  const previous = await figure.evaluate(el => el.previousElementSibling?.textContent);
  expect(previous).toContain(graph.anchor);
  expect(await figure.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  expect(await figure.locator(".inline-visual-graph-drawing").evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
}

async function checkHierarchy(figure: import("@playwright/test").Locator) {
  await expect(figure.locator("[data-graph-node]")).toHaveCount(7);
  await expect(figure.locator("[data-graph-edge]")).toHaveCount(6);
  await expect(figure.locator(".inline-visual-graph-key text").filter({ hasText: /^分为$/ })).toHaveCount(3);
  await expect(figure.locator(".inline-visual-graph-key text").filter({ hasText: /例如/ })).toHaveCount(3);
  const positions = await figure.locator("[data-graph-node]").evaluateAll(els => {
    const byName = new Map(els.map(el => [el.getAttribute("data-graph-node"), el.querySelector("rect")!.getBoundingClientRect().toJSON()]));
    return ["材料", "甲类", "乙类", "丙类", "A", "B", "C"].map(name => byName.get(name)!);
  });
  expect(positions[0].y).toBeLessThan(positions[1].y);
  expect(positions[1].y).toBe(positions[2].y);
  expect(positions[2].y).toBe(positions[3].y);
  for (let i = 1; i <= 3; i++) {
    expect(positions[i].x).toBe(positions[i + 3].x);
    expect(positions[i].y).toBeLessThan(positions[i + 3].y);
  }
  expect(await figure.locator(".inline-visual-graph-drawing").evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  await checkGraphRelations(figure, hierarchy, true);
}

async function checkExtremeBars(figure: import("@playwright/test").Locator) {
  const fills = await figure.locator(".inline-visual-bar-fill").evaluateAll(els => els.map(el => (el as HTMLElement).style.width));
  expect(fills).toEqual(["50%", "0%", "50%"]);
}

async function checkSignedBars(figure: import("@playwright/test").Locator, mixed: boolean) {
  const rows = figure.locator(".inline-visual-bar-row");
  const values = await rows.evaluateAll(elements => elements.map(row => {
    const track = row.querySelector(".inline-visual-bar-track")!.getBoundingClientRect();
    const fill = row.querySelector(".inline-visual-bar-fill")!.getBoundingClientRect();
    const zero = row.querySelector(".inline-visual-bar-zero")!.getBoundingClientRect();
    return { start: (fill.x - track.x) / track.width, length: fill.width / track.width, zero: (zero.x - track.x) / track.width };
  }));
  const zero = mixed ? .75 : 1;
  for (const value of values) expect(value.zero).toBeCloseTo(zero, 2);
  expect(values[0].start).toBeCloseTo(0, 2);
  expect(values[0].length).toBeCloseTo(zero, 2);
  expect(values[1].start).toBeCloseTo(zero, 2);
  expect(values[1].length).toBe(0);
  expect(values[2].start).toBeCloseTo(mixed ? .75 : 2/3, 2);
  expect(values[2].length).toBeCloseTo(mixed ? .25 : 1/3, 2);
}

async function checkStaticVisuals(flowFigure: import("@playwright/test").Locator, barsFigure: import("@playwright/test").Locator) {
  await expect(flowFigure.getByRole("list", { name: "流程阶段" }).getByRole("listitem")).toHaveCount(4);
  const stages = flowFigure.locator(".inline-visual-flow-stage");
  for (let i = 0; i < flow.stages.length; i++) {
    await expect(stages.nth(i)).toContainText(flow.stages[i]);
  }
  await expect(flowFigure.locator(".inline-visual-flow-arrow")).toHaveCount(3);
  await expect(barsFigure.getByRole("list", { name: "数值比较" }).getByRole("listitem")).toHaveCount(3);
  const rows = barsFigure.locator(".inline-visual-bar-row");
  for (let i = 0; i < bars.series.length; i++) {
    await expect(rows.nth(i)).toContainText(bars.series[i].label);
    await expect(rows.nth(i)).toContainText(bars.series[i].value + " " + bars.unit);
  }
  const lengths = await rows.evaluateAll(elements => elements.map(row => {
    const track = row.querySelector(".inline-visual-bar-track")!.getBoundingClientRect();
    const fill = row.querySelector(".inline-visual-bar-fill")!.getBoundingClientRect();
    return { x: fill.x, start: track.x, fraction: fill.width / track.width };
  }));
  for (const length of lengths) expect(length.x).toBeCloseTo(length.start, 1);
  expect(lengths[0].fraction).toBe(0);
  expect(lengths[1].fraction).toBeCloseTo(.25, 2);
  expect(lengths[2].fraction).toBeCloseTo(1, 2);
  for (const [figure, visual] of [[flowFigure, flow], [barsFigure, bars]] as const) {
    const previous = await figure.evaluate(el => el.previousElementSibling?.textContent);
    expect(previous).toContain(visual.anchor);
    await figure.locator("summary").click();
    await expect(figure.locator("details[open]")).toContainText(visual.evidence);
    await figure.locator("summary").click();
    expect(await figure.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  }
}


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
  await expect(steps.locator(".inline-visual-step-context")).toHaveText("两种方案 · 同一步对照");
  await expect(steps.locator(".inline-visual-step-position")).toHaveText("第 1 步 / 共 2 步");
  await expect(steps.locator(".inline-visual-track-index")).toHaveCount(0);
  await expect(steps.locator(".inline-visual-operation")).toHaveText(fixture.visuals[1].tracks.map((track: any) => track.operations[0].label));
  await expect(steps.locator(".inline-visual-takeaway")).toContainText("p、s");
  await expect(steps.locator('[data-track="2"] [data-node="2"].is-detached')).toHaveCount(1);
  await expect(steps.locator('[data-track="1"] [data-node="2"].is-detached')).toHaveCount(0);
  await steps.getByRole("button", { name: "初始状态" }).click();
  await expect(steps.locator(".inline-visual-step-position")).toHaveText("初始状态 / 共 2 步");
  await expect(steps.locator(".inline-visual-node.is-detached")).toHaveCount(0);
  await expect(steps.locator(".inline-visual-state").first()).toContainText("r（未画出指向）");
  await expect(steps.locator(".inline-visual-takeaway")).toContainText("当前各组的指向一致");
  await expect(steps.locator("[data-edge='0-2']")).toHaveCount(2);
  await steps.getByRole("button", { name: "初始状态" }).press("End");
  await expect(steps.getByRole("button", { name: "第 2 步" })).toBeFocused();
  await expect(steps.locator(".inline-visual-step-position")).toHaveText("第 2 步 / 共 2 步");
  await expect(steps.locator(".inline-visual-operation")).toHaveText(fixture.visuals[1].tracks.map((track: any) => track.operations[1].label));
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
    result.chapters[0].markdown = [...replayed, flow, bars, graph, signedBars, negativeBars, hierarchy, extremeBars, numberedGraph].map(v => v.anchor).join("\n\n");
    result.chapters[0].visuals = [...replayed, flow, bars, graph, signedBars, negativeBars, hierarchy, extremeBars, numberedGraph];
    await route.fulfill({response, json: result});
  });
  await page.setViewportSize({width: 1280, height: 1000});
  await page.reload();
  await expect(figures).toHaveCount(13);
  await checkStaticVisuals(figures.nth(5), figures.nth(6));
  await checkAdaptiveGraph(figures.nth(7));
  await checkSignedBars(figures.nth(8), true);
  await checkSignedBars(figures.nth(9), false);
  await checkHierarchy(figures.nth(10));
  await checkExtremeBars(figures.nth(11));
  await expect(figures.nth(12).locator(".inline-visual-graph-key text")).toHaveText(numberedGraph.edges[0].label);
  await checkGraphRelations(figures.nth(12), numberedGraph, true);
  await figures.nth(10).screenshot({ path: test.info().outputPath("reader-adaptive-hierarchy.png"), animations: "disabled" });
  await figures.nth(7).screenshot({ path: test.info().outputPath("reader-adaptive-graph.png"), animations: "disabled" });
  await figures.nth(8).screenshot({ path: test.info().outputPath("reader-signed-bars.png"), animations: "disabled" });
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
  await checkStaticVisuals(figures.nth(5), figures.nth(6));
  await checkAdaptiveGraph(figures.nth(7));
  await checkSignedBars(figures.nth(8), true);
  await checkSignedBars(figures.nth(9), false);
  await checkHierarchy(figures.nth(10));
  await checkExtremeBars(figures.nth(11));
  await checkGraphRelations(figures.nth(12), numberedGraph, true);
  await figures.nth(10).screenshot({ path: test.info().outputPath("reader-adaptive-hierarchy-mobile.png"), animations: "disabled" });
  await figures.nth(7).screenshot({ path: test.info().outputPath("reader-adaptive-graph-mobile.png"), animations: "disabled" });
  await expect(figures.nth(5).locator(".inline-visual-flow")).toHaveCSS("flex-direction", "column");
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
    result.chapters[0].markdown += "\n\n" + [fixture.visuals[0], flow, bars, graph].map(v => v.anchor).join("\n\n");
    result.chapters[0].visuals = [fixture.visuals[0], flow, bars, graph, {...fixture.visuals[1], anchor:"不存在的段落位置"}];
    await route.fulfill({ response, json: result });
  });
  await page.reload();
  await expect(body.locator(".inline-visual")).toHaveCount(4);
  await checkStaticVisuals(body.locator(".inline-visual").nth(1), body.locator(".inline-visual").nth(2));
  await checkAdaptiveGraph(body.locator(".inline-visual").nth(3));
  await expect(body.locator("[data-edge='0-0']")).toHaveCount(2);
  await body.locator(".time-button").first().click();
  await expect(body.locator(".inline-visual").first()).toBeVisible();
});
