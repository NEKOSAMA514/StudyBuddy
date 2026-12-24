import { expect, test } from "@playwright/test";
import { randomUUID } from "node:crypto";
import type { TrajectorySpec } from "../src/notes/Trajectory";

const process: TrajectorySpec = {
  kind: "trajectory",
  mode: "process",
  question: "主人公的离乡之旅经过了哪些转折？",
  anchor: "人物离乡后的经历",
  evidence: ["他一个人离开了家乡。", "同伴不得不与他告别。", "他仍盼望找到真正的家园。"],
  axis: "主人公的经历",
  points: [
    { phase: "出发", label: "独自离乡", move: "start", status: "observed", evidence: "他一个人离开了家乡。" },
    { phase: "同行", label: "认识新同伴", move: "flat", status: "observed", evidence: "他遇到了新的同伴。" },
    { phase: "同行", label: "一起踏上旅途", move: "flat", status: "observed", evidence: "他们一起踏上旅途。" },
    { phase: "离别", label: "同伴告别", move: "flat", status: "observed", evidence: "同伴不得不与他告别。" },
    { phase: "离别", label: "他选择继续前进", move: "flat", status: "observed", evidence: "他独自走向远方。" },
    { phase: "愿望", label: "找到新的家园", move: "flat", status: "goal", evidence: "他仍盼望找到真正的家园。" },
  ],
};
const trend: TrajectorySpec = {
  kind: "trajectory",
  mode: "trend",
  question: "手作商品的市场需求发生了哪些变化？",
  anchor: "需求随着商品推广变化",
  evidence: ["试销初期关注度并不高。", "短视频传播使订单明显增长。", "同类商家进入后，需求有所回落。"],
  evidence_source: "note",
  axis: "市场需求",
  points: [
    { phase: "试销", label: "关注度低", move: "start", status: "observed", evidence: "试销初期关注度并不高。" },
    { phase: "推广", label: "传播带来订单", move: "up", status: "observed", evidence: "短视频传播使订单明显增长。" },
    { phase: "推广", label: "需求维持", move: "flat", status: "observed", evidence: "此后订单趋于平稳。" },
    { phase: "竞争", label: "需求回落", move: "down", status: "observed", evidence: "同类商家进入后，需求有所回落。" },
  ],
};

test("trajectory renders general process and qualitative trend differently in the real reader", async ({ page, request }) => {
  expect((await (await request.get("/__test__/identity")).json()).fake_services_used).toBe(true);
  expect((await request.put("/api/v1/settings/model", { data: { token: "test-only", stream: false } })).ok()).toBe(true);
  await page.goto("/#summary");
  await page.getByLabel("选择本地文件", { exact: true }).setInputFiles({
    name: "trajectory-" + randomUUID() + ".txt", mimeType: "text/plain",
    buffer: Buffer.from([...process.points, ...trend.points].map(point => point.evidence).join(" ")),
  });
  await page.getByRole("button", { name: "开始处理", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "生成笔记" });
  await dialog.getByRole("radio", { name: "简洁笔记" }).check();
  await dialog.getByRole("button", { name: "生成笔记", exact: true }).click();
  await expect(page.locator("#document-notes .note-markdown").first()).toBeVisible({ timeout: 25000 });
  let replay = process;
  // Production reader receives persisted-shaped fixtures; no supplier call.
  await page.route(/\/api\/v1\/document-analyses\/[^/?]+$/, async route => {
    const response = await route.fetch({ maxRetries: 2 });
    const result = await response.json();
    result.chapters[0].markdown = replay.anchor;
    result.chapters[0].visuals = [replay];
    await route.fulfill({ response, json: result });
  });
  const chart = page.locator('figure[data-visual-kind="trajectory"]');
  const horizontal = chart.locator(".trajectory-lines.is-horizontal line");
  const segments = () => horizontal.evaluateAll(lines => lines.map(line => ({
    y1: Number(line.getAttribute("y1")), y2: Number(line.getAttribute("y2")), dash: getComputedStyle(line).strokeDasharray,
  })));

  await page.reload();
  await expect(chart).toBeVisible();
  await expect(chart.locator("[data-trajectory-mode=process]")).toBeVisible();
  await expect(chart).toContainText("按先后顺序，不表示高低");
  await expect(chart.getByRole("list", { name: "轨迹阶段" }).getByRole("listitem")).toHaveCount(6);
  await expect(chart.locator(".trajectory-groups .is-group")).toHaveText(["同行", "离别"]);
  await expect(horizontal).toHaveCount(5);
  expect((await segments()).every(({y1,y2}) => y1 === 50 && y2 === 50)).toBe(true);
  expect((await segments()).slice(0, -1).every(({dash}) => dash === "none")).toBe(true);
  expect((await segments()).at(-1)!.dash).not.toBe("none");
  await expect(chart.getByRole("listitem").last()).toHaveClass(/is-goal/);
  await expect(chart.getByRole("listitem").last()).toContainText("未实现目标");
  for (const [i, point] of process.points.entries()) {
    const row = chart.getByRole("listitem").nth(i);
    await expect(row).toContainText(point.phase);
    await expect(row.getByText(point.label, {exact: true})).toBeVisible();
  }
  await chart.screenshot({path: test.info().outputPath("process-desktop.png"), animations:"disabled"});
  await page.setViewportSize({width:375, height:812});
  expect(await chart.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  const verticalProcess = chart.locator(".trajectory-lines.is-vertical line");
  expect(await verticalProcess.evaluateAll(lines => lines.every(line => line.getAttribute("x1") === line.getAttribute("x2")))).toBe(true);
  await chart.screenshot({path: test.info().outputPath("process-mobile.png"), animations:"disabled"});
  await chart.locator(".inline-visual-evidence > summary").click();
  await expect(chart.getByText((process.evidence as string[])[0], {exact:true})).toBeVisible();
  await page.waitForTimeout(2500);
  await expect(chart.getByText((process.evidence as string[])[0], {exact:true})).toBeVisible();

  replay = trend;
  await page.setViewportSize({width:1280, height:871});
  await page.reload();
  await expect(chart.locator("[data-trajectory-mode=trend]")).toBeVisible();
  await expect(chart).toContainText("仅表示方向，不表示幅度");
  await expect(horizontal).toHaveCount(3);
  expect((await segments()).map(({y1,y2}) => Math.sign(y2-y1))).toEqual([-1, 0, 1]);
  expect((await segments()).every(({dash}) => dash === "none")).toBe(true);
  await expect(chart.getByText("未实现目标", {exact:true})).toHaveCount(0);
  for (const [i, point] of trend.points.entries()) {
    await expect(chart.getByRole("listitem").nth(i).getByText(point.label, {exact:true})).toBeVisible();
  }
  await chart.screenshot({path:test.info().outputPath("trend-desktop.png"),animations:"disabled"});
  await page.setViewportSize({width:375,height:812});
  expect(await chart.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  const verticalTrend = chart.locator(".trajectory-lines.is-vertical line");
  expect(await verticalTrend.evaluateAll(lines => lines.map(line => Math.sign(Number(line.getAttribute("x2")) - Number(line.getAttribute("x1")))))).toEqual([1,0,-1]);
  await chart.screenshot({path:test.info().outputPath("trend-mobile.png"),animations:"disabled"});

  // Two observed points are enough for a monotonic trend.
  replay = {...trend, points: trend.points.slice(0,2)};
  await page.reload();
  await expect(chart.getByRole("listitem")).toHaveCount(2);
  await expect(horizontal).toHaveCount(1);

  // Guard malformed/unknown modes and process moves at the reader boundary.
  replay = {...process, points: process.points.map((point,index) => index === 1 ? {...point, move:"up"} : point)};
  await page.reload();
  await expect(page.locator("#document-notes .note-markdown").first()).toContainText(replay.anchor);
  await expect(chart).toHaveCount(0);
  replay = {...trend, points: []};
  await page.reload();
  await expect(page.locator("#document-notes .note-markdown").first()).toContainText(replay.anchor);
  await expect(chart).toHaveCount(0);
});
