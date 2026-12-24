import { expect, test } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";

test("reader keeps material, note and mixed evidence distinguishable and collapsed", async ({ page, request }) => {
  expect((await (await request.get("/__test__/identity")).json()).fake_services_used).toBe(true);
  expect((await request.put("/api/v1/settings/model", { data: { token: "test-only", stream: false } })).ok()).toBe(true);
  const fixture = JSON.parse(readFileSync("../backend/tests/fixtures/inline-visual-note.json", "utf8"));
  await page.goto("/#summary");
  await page.getByLabel("\u9009\u62e9\u672c\u5730\u6587\u4ef6", { exact: true }).setInputFiles({
    name: "evidence-source-" + randomUUID() + ".txt", mimeType: "text/plain",
    buffer: Buffer.from(fixture.visuals.map((v: { evidence: string }) => v.evidence).join(" ")),
  });
  await page.getByRole("button", { name: "\u5f00\u59cb\u5904\u7406", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "\u751f\u6210\u7b14\u8bb0" });
  await dialog.getByRole("radio", { name: "\u7b80\u6d01\u7b14\u8bb0" }).check();
  await dialog.getByRole("button", { name: "\u751f\u6210\u7b14\u8bb0", exact: true }).click();
  await expect(page.locator("#document-notes .note-markdown").first()).toBeVisible({ timeout: 25000 });

  const oldCompare = fixture.visuals[0];
  const noteCompare = { ...oldCompare, question: "Note comparison", anchor: "Comparison note anchor", evidence: "Comparison note evidence", evidence_source: "note" };
  const noteSteps = { ...fixture.visuals[1], question: "Note steps", anchor: "Steps note anchor", evidence: ["Steps note evidence", "A separate steps excerpt"], evidence_source: "note" };
  const noteFlow = { kind: "flow", question: "Note flow", anchor: "Flow note anchor", evidence: "Flow note evidence", evidence_source: "note", stages: ["Collect", "Submit"] };
  const noteBars = { kind: "bars", question: "Note bars", anchor: "Bars note anchor", evidence: "Bars note evidence", evidence_source: "note", unit: "s", series: [{ label: "A", value: 2 }, { label: "B", value: 3 }] };
  const noteDrawing = {
    kind: "drawing", question: "Note drawing", anchor: "Drawing note anchor", evidence: "Drawing note evidence", evidence_source: "note",
    svg: '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="240" viewBox="0 0 640 240"><rect x="10" y="10" width="620" height="220" fill="#f4f6f5"/><circle cx="120" cy="120" r="48" fill="#246355"/><text x="200" y="120" fill="#222" font-size="24">\u793a\u610f A &amp; B, 100%</text></svg>',
  };
  const noteScene = {
    kind: "scene", question: "Note scene", anchor: "Scene note anchor", evidence: "Scene note evidence", evidence_source: "note",
    entities: ["Pressure"], frames: [{ label: "Start", evidence: "Pressure is steady.", states: ["Unchanged"] }, { label: "End", evidence: "Pressure increases.", states: ["Increases"] }],
  };
  const noteGraph = {
    kind: "graph", question: "Note graph", anchor: "Graph note anchor", evidence: ["Graph note evidence", "A separate graph excerpt"], evidence_source: "note",
    nodes: ["A", "B"], edges: [{ source: "A", target: "B", label: "leads to", evidence: "A leads to B." }],
  };
  const mixed = {
    kind: "interpretation", question: "Mixed evidence graph", anchor: "Mixed relationship anchor",
    nodes: ["A", "B", "C"], edges: [
      { source: "A", target: "B", label: "contains", evidence: "A contains B in the material." },
      { source: "B", target: "C", label: "contains", evidence: ["B contains C in the note.", "Another independent note excerpt."], evidence_source: "note" },
    ],
  };
  const visuals = [oldCompare, noteCompare, noteSteps, noteFlow, noteBars, noteDrawing, noteScene, noteGraph, mixed];
  const markdown = visuals.map(v => v.anchor).concat(visuals.filter(v => v.evidence_source === "note").flatMap(v => v.evidence), noteScene.frames.map(f => f.evidence), mixed.edges[1].evidence, noteGraph.edges[0].evidence).flat().join("\n\nUnrelated paragraph.\n\n");
  // Replay the persisted API shape through the actual document reader; no cloud model call.
  await page.route(/\/api\/v1\/document-analyses\/[^/?]+$/, async route => {
    const response = await route.fetch({ maxRetries: 2 });
    const result = await response.json();
    result.chapters[0].markdown = markdown;
    result.chapters[0].visuals = visuals;
    await route.fulfill({ response, json: result });
  });
  await page.reload();

  const figure = (q: string) => page.getByRole("figure", { name: q, exact: true });
  for (const v of [oldCompare, noteCompare, noteSteps, noteFlow, noteBars, noteDrawing, noteScene]) {
    const disclosure = figure(v.question).locator(":scope > details.inline-visual-evidence");
    await expect(disclosure).not.toHaveAttribute("open", "");
    for (const part of [v.evidence].flat()) await expect(disclosure.getByText(part, { exact: true })).toBeHidden();
    await disclosure.locator("summary").click();
    await expect(disclosure.locator("summary")).toHaveText(v.evidence_source === "note" ? "\u67e5\u770b\u7b14\u8bb0\u539f\u53e5" : "\u67e5\u770b\u6750\u6599\u539f\u53e5");
    for (const part of [v.evidence].flat()) await expect(disclosure.getByText(part, { exact: true })).toBeVisible();
    if (Array.isArray(v.evidence)) await expect(disclosure.locator(".inline-visual-evidence-excerpt")).toHaveText(v.evidence);
    else await expect(disclosure.locator(".inline-visual-evidence-excerpt")).toHaveCount(0);
    await disclosure.locator("summary").click();
  }
  const drawing = figure(noteDrawing.question);
  const image = drawing.getByRole("img", { name: noteDrawing.question, exact: true });
  await expect(image).toBeVisible();
  await expect.poll(() => image.evaluate((node: HTMLImageElement) => node.complete && node.naturalWidth === 640)).toBe(true);
  expect(decodeURIComponent((await image.getAttribute("src"))!.split(",")[1])).toBe(noteDrawing.svg);
  await expect(drawing.locator("svg,object,iframe")).toHaveCount(0);
  await drawing.screenshot({ path: test.info().outputPath("drawing-desktop.png") });
  await figure(noteScene.question).getByRole("button", { name: /Start/ }).click();
  const sceneEvidence = figure(noteScene.question).locator(".inline-visual-scene-evidence");
  await expect(sceneEvidence).not.toHaveAttribute("open", "");
  await sceneEvidence.locator("summary").click();
  await expect(sceneEvidence.getByText("\u7b14\u8bb0\u539f\u53e5", { exact: true })).toBeVisible();
  await expect(sceneEvidence.getByText(noteScene.frames[0].evidence, { exact: true })).toBeVisible();

  const graph = figure(noteGraph.question);
  const graphDetails = graph.locator(".inline-visual-graph-disclosure");
  await expect(graphDetails).not.toHaveAttribute("open", "");
  await graphDetails.locator(":scope > summary").click();
  await expect(graphDetails.getByText("\u56fe\u6240\u4f9d\u636e\u7684\u7b14\u8bb0\u539f\u53e5")).toBeVisible();
  await expect(graphDetails.locator(".inline-visual-graph-source .inline-visual-evidence-excerpt")).toHaveText(noteGraph.evidence);
  await graphDetails.locator("li summary").click();
  await expect(graphDetails.locator("li summary")).toHaveText("\u7b14\u8bb0\u539f\u53e5");
  await expect(graphDetails.getByText(noteGraph.edges[0].evidence, { exact: true })).toBeVisible();

  const mixGraph = figure(mixed.question);
  const mixedDetails = mixGraph.locator(".inline-visual-graph-disclosure");
  await expect(mixedDetails).not.toHaveAttribute("open", "");
  await expect(mixedDetails.locator(":scope > summary")).toHaveText("\u67e5\u770b\u56fe\u8868\u4f9d\u636e");
  await mixGraph.screenshot({ path: test.info().outputPath("mixed-collapsed.png") });
  await mixedDetails.locator(":scope > summary").click();
  const rows = mixedDetails.locator("li");
  await expect(rows.nth(0).locator("summary")).toHaveText("\u6750\u6599\u539f\u53e5");
  await expect(rows.nth(1).locator("summary")).toHaveText("\u7b14\u8bb0\u539f\u53e5");
  for (const [i, e] of mixed.edges.entries()) {
    for (const part of [e.evidence].flat()) await expect(rows.nth(i).getByText(part, { exact: true })).toBeHidden();
    await rows.nth(i).locator("summary").click();
    for (const part of [e.evidence].flat()) await expect(rows.nth(i).getByText(part, { exact: true })).toBeVisible();
    if (Array.isArray(e.evidence)) await expect(rows.nth(i).locator(".inline-visual-evidence-excerpt")).toHaveText(e.evidence);
  }
  await page.setViewportSize({ width: 1280, height: 1200 });
  await mixGraph.screenshot({ path: test.info().outputPath("mixed-expanded.png") });
  await page.setViewportSize({ width: 375, height: 1000 });
  await page.waitForTimeout(400);
  const figureBox = (await drawing.boundingBox())!;
  const imageBox = (await image.boundingBox())!;
  expect(imageBox.width).toBeLessThanOrEqual(figureBox.width);
  expect(imageBox.x + imageBox.width).toBeLessThanOrEqual(375);
  expect(imageBox.height / imageBox.width).toBeCloseTo(240 / 640, 2);
  await drawing.screenshot({ path: test.info().outputPath("drawing-mobile.png") });
  for (const part of mixed.edges[1].evidence) await expect(rows.nth(1).getByText(part, { exact: true })).toBeVisible();
  await mixGraph.screenshot({ path: test.info().outputPath("mixed-mobile.png") });
});
