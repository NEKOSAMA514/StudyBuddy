import { expect, test } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";

test("causal tracing preserves parallel paths, feedback and static taxonomy", async ({ page, request }) => {
  expect((await (await request.get("/__test__/identity")).json()).fake_services_used).toBe(true);
  expect((await request.put("/api/v1/settings/model", { data: { token: "test-only", stream: false } })).ok()).toBe(true);
  const fixture = JSON.parse(readFileSync("../backend/tests/fixtures/inline-visual-note.json", "utf8"));
  await page.goto("/#summary");
  await page.getByLabel("选择本地文件", { exact: true }).setInputFiles({
    name: "trace-" + randomUUID() + ".txt", mimeType: "text/plain",
    buffer: Buffer.from(fixture.visuals.map((v: {evidence:string}) => v.evidence).join(" ")),
  });
  await page.getByRole("button", { name: "开始处理", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "生成笔记" });
  await dialog.getByRole("radio", { name: "简洁笔记" }).check();
  await dialog.getByRole("button", { name: "生成笔记", exact: true }).click();
  const figures = page.locator("#document-notes .note-markdown figure.inline-visual");
  await expect(page.locator("#document-notes .note-markdown").first()).toBeVisible({timeout: 25000});
  const causal = {
    kind: "graph", question: "因果路径", anchor: "因果路径示例", nodes: ["A", "B", "C", "D", "E"],
    edges: [
      {source:"A", target:"B", label:"导致", evidence:"A导致B"},
      {source:"A", target:"C", label:"引起", evidence:"A引起C"},
      {source:"B", target:"D", label:"促进", evidence:"B促进D"},
      {source:"C", target:"D", label:"抑制", evidence:"C抑制D"},
      {source:"D", target:"A", label:"影响", evidence:"D影响A"},
      {source:"A", target:"E", label:"包括", evidence:"A包括E"},
    ],
    evidence:"A导致B，A引起C，B促进D，C抑制D，D影响A，A包括E",
  };
  const taxonomy = {
    kind:"graph", question:"分类关系", anchor:"分类关系示例", nodes:["材料","甲","乙"],
    edges:[
      {source:"材料", target:"甲", label:"分为", evidence:"材料分为甲、乙"},
      {source:"材料", target:"乙", label:"分为", evidence:"材料分为甲、乙"},
    ], evidence:"材料分为甲、乙",
  };
  await page.route(/\/api\/v1\/document-analyses\/[^/?]+$/, async route => {
    const response = await route.fetch();
    const result = await response.json();
    result.chapters[0].markdown = [causal.anchor, taxonomy.anchor].join("\n\n");
    result.chapters[0].visuals = [causal, taxonomy];
    await route.fulfill({response, json:result});
  });
  await page.reload();
  const graph = figures.first();
  await expect(graph).toContainText("因果路径");
  await expect(figures.last().getByRole("button", {name:"跟随影响"})).toHaveCount(0);
  const current = graph.locator('[data-graph-edge][data-trace-state="current"]');
  const next = graph.getByRole("button", {name:"下一层"});
  await expect(graph.locator("[data-graph-edge]")).toHaveCount(6);
  await graph.getByRole("button", {name:"跟随影响"}).click();
  await expect(graph.locator('[data-graph-node="A"]')).toHaveAttribute("data-trace-state", "origin");
  await expect(current).toHaveCount(0);
  const drawingOffset = () => graph.evaluate(el => el.querySelector(".inline-visual-graph-drawing")!.getBoundingClientRect().y - el.getBoundingClientRect().y);
  const initialOffset = await drawingOffset();
  await next.click();
  await expect(current).toHaveCount(2);
  await expect(graph.locator('[data-graph-edge="0"]')).toHaveAttribute("data-trace-state", "current");
  await expect(graph.locator('[data-graph-edge="1"]')).toHaveAttribute("data-trace-state", "current");
  await expect(graph.locator('[data-graph-edge="5"]')).not.toHaveAttribute("data-trace-state", /.+/);
  await expect(graph.locator(".graph-trace-summary")).toContainText("直接影响");
  await next.click();
  await expect(current).toHaveCount(2);
  await expect(graph.locator('[data-graph-node="D"]')).toHaveAttribute("data-trace-state", "current");
  await expect(graph.locator(".graph-trace-summary")).toContainText("间接影响路径");
  expect(await drawingOffset()).toBeCloseTo(initialOffset, 0);
  await graph.screenshot({path:test.info().outputPath("causal-convergence.png"), animations:"disabled"});
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect(current.first()).toHaveCSS("animation-name", "none");
  await next.click();
  await expect(current).toHaveCount(1);
  await expect(next).toBeDisabled();
  await expect(graph.locator(".graph-trace-summary")).toContainText("本层无新节点");
  await graph.getByLabel("选择影响起点").selectOption("B");
  await expect(graph.locator('[data-graph-node="B"]')).toHaveAttribute("data-trace-state", "origin");
  await next.click();
  await expect(current).toHaveCount(1);
  await expect(graph.locator('[data-graph-edge="2"]')).toHaveAttribute("data-trace-state", "current");
  const disclosure = graph.locator(".inline-visual-graph-disclosure");
  if (await disclosure.count()) await disclosure.locator(":scope > summary").click();
  const relation = graph.locator(".inline-visual-graph-relations li").nth(2);
  await relation.locator("summary").click();
  await expect(relation).toContainText("B促进D");
  await page.setViewportSize({width: 375,height: 812});
  await expect(graph.getByRole("button", {name:"下一层"})).toBeVisible();
  expect(await graph.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  await graph.screenshot({path:test.info().outputPath("causal-mobile.png"), animations:"disabled"});
  await graph.getByRole("button", {name:"返回完整关系图"}).click();
  await expect(graph.locator("[data-trace-state]")).toHaveCount(0);
  await expect(graph.locator("[data-graph-edge]")).toHaveCount(6);
});
