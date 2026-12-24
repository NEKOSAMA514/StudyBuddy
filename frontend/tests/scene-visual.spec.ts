import { test, expect } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import type { DocumentFile } from "../src/types";
import type { SceneSpec } from "../src/notes/ScenePlayer";

const scene: SceneSpec = {
  kind: "scene", anchor: "Observation anchor", question: "How do conditions affect the two reactions?",
  evidence: "Initial: reaction A is stable, reaction B is stable. Heating: reaction A is favored, reaction B is opposed, catalyst is not involved. Cooling: reaction A is opposed, reaction B is favored, catalyst is not involved.",
  entities: ["Reaction A", "Reaction B", "Catalyst"],
  frames: [
    { label: "Initial", evidence: "Initial: reaction A is stable, reaction B is stable.", states: ["Stable", "Stable", null] },
    { label: "Heating", evidence: "Heating: reaction A is favored, reaction B is opposed, catalyst is not involved.", states: ["Favored", "Opposed", "Not involved"] },
    { label: "Cooling", evidence: "Cooling: reaction A is opposed, reaction B is favored, catalyst is not involved.", states: ["Opposed", "Favored", "Not involved"] },
  ],
};

const directional: SceneSpec = {
  kind:"scene", anchor:"Directional anchor", question:"How does the pressure change?",
  evidence:"Initially: pressure is unchanged. Then: pressure increases. Finally: pressure decreases.",
  entities:["Pressure"],
  frames:[
    {label:"Initially", evidence:"Initially: pressure is unchanged.", states:["Unchanged"]},
    {label:"Then", evidence:"Then: pressure increases.", states:["Increases"]},
    {label:"Finally", evidence:"Finally: pressure decreases.", states:["Decreases"]}
  ],
};

const formula: SceneSpec = {
  kind: "scene", anchor: "Formula anchor", question: "Observe K^\u2296 alongside a long descriptive title and plain API fields",
  evidence: "Formula labels are the three conditions; state descriptions are literal.",
  entities: ["K^{\\ominus}", "request_id"],
  frames: [
    {label: "$(\\Delta_{\\mathrm{r}}G_{\\mathrm{m}})_{T,p} < 0$", evidence: "A", states: ["\u81ea\u53d1\u5730\u5411\u53f3\u8fdb\u884c", "ordinary free-text label"]},
    {label: "$(\\Delta_{\\mathrm{r}}G_{\\mathrm{m}})_{T,p} > 0$", evidence: "B", states: ["\u81ea\u53d1\u5730\u5411\u5de6\u8fdb\u884c\uff0c\u4e0d\u53ef\u80fd\u81ea\u53d1\u5411\u53f3\u8fdb\u884c", "ordinary free-text label"]},
    {label: "$(\\Delta_{\\mathrm{r}}G_{\\mathrm{m}})_{T,p} = 0$", evidence: "C", states: ["\u8fbe\u5230\u5e73\u8861", "ordinary free-text label"]},
  ],
};

const horizontal: SceneSpec = {
  ...formula, anchor:"Horizontal anchor", question:"How does the reaction direction depend on the Gibbs condition?",
  entities:["\u53cd\u5e94"], frames:formula.frames.map(frame => ({ ...frame, states:[frame.states[0]] })),
};
const mixed: SceneSpec = {
  kind:"scene", anchor:"Mixed anchor", question:"When direction is not fully known, what can be compared?",
  entities:["Object"], frames:[
    {label:"A", evidence:"A", states:["Increases"]},
    {label:"B", evidence:"B", states:["\u5411\u53f3\u79fb\u52a8"]},
    {label:"C", evidence:"C", states:[null]},
  ],
};

test("scene preserves entities, compares conditions, supports playback and reader refresh", async ({ page, request }) => {
  expect((await (await request.get("/__test__/identity")).json()).fake_services_used).toBe(true);
  expect((await request.put("/api/v1/settings/model", { data: { token: "test-only", stream: false } })).ok()).toBe(true);
  const fixture = JSON.parse(readFileSync("../backend/tests/fixtures/inline-visual-note.json", "utf8"));
  const name = "e2e-inline-visual-scene-" + randomUUID() + ".txt";
  const source = fixture.visuals.map((v: {evidence:string}) => v.evidence).join(" ");
  await page.goto("/#summary");
  await page.getByLabel("选择本地文件", { exact: true }).setInputFiles({ name, mimeType: "text/plain", buffer: Buffer.from(source) });
  await page.getByRole("button", { name: "开始处理", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "生成笔记" });
  await dialog.getByRole("radio", { name: "简洁笔记" }).check();
  await dialog.getByRole("button", { name: "生成笔记", exact: true }).click();
    await expect(page.locator("#document-notes .note-markdown").first()).toBeVisible({ timeout: 25000 });
  await page.route(/\/api\/v1\/document-analyses\/[^/?]+$/, async route => {
    const response = await route.fetch();
    const result = await response.json();
    result.chapters[0].markdown = scene.anchor + "\n\n" + directional.anchor + "\n\n" + formula.anchor + "\n\n" + horizontal.anchor + "\n\n" + mixed.anchor + "\n\n" + fixture.visuals[1].anchor;
    result.chapters[0].visuals = [scene, directional, formula, horizontal, mixed, fixture.visuals[1]];
    await route.fulfill({ response, json: result });
  });
  // Ensure the background library poll actually commits a new render.
  let backgroundTitle = "Before poll";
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
  const all = page.locator(".inline-visual", {has: page.locator(".inline-visual-scene")});
  await expect(all).toHaveCount(5);
  const figure = all.first();
  const direct = all.nth(1);
  const math = all.nth(2);
  const reaction = all.nth(3);
  const fallback = all.nth(4);
  await expect(math.locator(".inline-visual-scene-entity").first().locator(".katex")).toHaveCount(1);
  await expect(math.locator(".inline-visual-scene-entity").nth(1)).toHaveText("request_id");
  await expect(math.locator(".inline-visual-scene-entity").nth(1).locator(".katex")).toHaveCount(0);
  await expect(math.locator(".inline-visual-question .katex")).toHaveCount(1);
  await expect(math.locator(".inline-visual-scene-timeline .katex")).toHaveCount(3);
  await expect(math.locator(".is-after > span:not(.inline-visual-scene-sizer) .inline-visual-scene-direction.is-left")).toHaveText("\u2190");
  await math.locator(".inline-visual-scene-timeline button").nth(0).click();
  await expect(math.locator(".is-after > span:not(.inline-visual-scene-sizer) .inline-visual-scene-direction.is-right")).toHaveText("\u2192");
  await math.locator(".inline-visual-scene-timeline button").nth(2).click();
  await expect(math.locator(".is-after > span:not(.inline-visual-scene-sizer) .inline-visual-scene-direction.is-balance")).toHaveText("=");
  await expect(direct.locator("[data-scene-entity]")).toHaveCount(1);
  await expect(direct.locator(".inline-visual-scene-board")).toHaveCount(0);
  await expect(direct.locator("[data-axis='vertical']")).toHaveAttribute("data-direction","up");
  await expect(direct.locator("[data-direction-choice]")).toHaveText(["=","\u2191","\u2193"]);
  await expect(direct.locator("[data-direction-path='up']")).toHaveCount(1);
  await direct.locator(".inline-visual-scene-timeline button").nth(2).click();
  await expect(direct.locator("[data-direction-path='down']")).toHaveCount(1);
  await direct.locator(".inline-visual-scene-timeline button").nth(0).click();
  await expect(direct.locator("[data-direction-path]")).toHaveCount(0);
  await expect(direct.locator(".inline-visual-scene-neutral")).toHaveText("=");

  await expect(reaction.locator(".inline-visual-scene-board")).toHaveCount(0);
  await expect(reaction.locator(".inline-visual-scene-caption")).toHaveCount(0);
  await expect(reaction.locator("[data-axis='horizontal']")).toHaveAttribute("data-direction","left");
  await expect(reaction.locator("[data-direction-choice]")).toHaveText(["\u2192","\u2190","="]);
  await expect(reaction.locator(".inline-visual-scene-timeline .katex")).toHaveCount(3);
  const origin = () => reaction.locator(".inline-visual-scene-direction-origin").evaluate(el => {
    const {x,y,width,height}=el.getBoundingClientRect(), p=el.parentElement!.getBoundingClientRect();
    return [x-p.x,y-p.y,width,height];
  });
  const firstOrigin = await origin();
  await expect(reaction.locator("[data-direction-path='left']")).toHaveCount(1);
  await expect(reaction.locator("[data-direction-path='right']")).toHaveCount(0);
  await expect(reaction.locator(".inline-visual-scene-direction-statement > strong")).toHaveText(horizontal.frames[1].states[0]!);
  await reaction.locator(".inline-visual-scene-timeline button").nth(0).click();
  await expect(reaction.locator("[data-direction-path='right']")).toHaveCount(1);
  expect(await origin()).toEqual(firstOrigin);
  await reaction.locator(".inline-visual-scene-timeline button").nth(2).click();
  await expect(reaction.locator("[data-direction-path]")).toHaveCount(0);
  await expect(reaction.locator(".inline-visual-scene-neutral")).toHaveText("=");
  expect(await origin()).toEqual(firstOrigin);
  await reaction.locator(".inline-visual-scene-timeline button").nth(1).click();
  await reaction.screenshot({path:test.info().outputPath("scene-direction-desktop.png"),animations:"disabled"});
  await expect(fallback.locator(".inline-visual-scene-board")).toHaveCount(1);
  await expect(fallback.locator(".inline-visual-scene-direction-diagram")).toHaveCount(0);
  await expect(figure.locator(".inline-visual-scene-timeline button").nth(1)).toHaveAttribute("aria-pressed", "true");
  const rows = figure.locator("[data-scene-entity]");
  await expect(rows).toHaveCount(3);
  const known = rows.nth(0);
  await expect(known.locator(".is-after > span:not(.inline-visual-scene-sizer)")).toHaveText("Favored");
  await expect(known).toHaveClass(/is-changed/);
  await expect(rows.nth(2)).not.toHaveClass(/is-changed/);
  await expect(rows.nth(2).locator(".inline-visual-scene-arrow")).toHaveText("?");

  const offsets = () => rows.evaluateAll(els => els.map(el => {
    const r = el.getBoundingClientRect();
    const p = el.parentElement!.getBoundingClientRect();
    return [r.x-p.x, r.y-p.y, r.width, r.height];
  }));
  const before = await offsets();
  const buttons = figure.locator(".inline-visual-scene-timeline button");
  await buttons.nth(1).press("End");
  await expect(buttons.nth(2)).toBeFocused();
  await expect(known.locator(".is-after > span:not(.inline-visual-scene-sizer)")).toHaveText("Opposed");
  expect(await offsets()).toEqual(before);
  await figure.locator(".inline-visual-scene-evidence summary").click();
  await expect(figure.locator(".inline-visual-scene-evidence[open]")).toContainText(scene.frames[2].evidence);
  backgroundTitle = "After poll";
  await expect(page.locator(".sidebar")).toContainText(backgroundTitle);
  await expect(buttons.nth(2)).toHaveAttribute("aria-pressed", "true");
  await expect(figure.locator(".inline-visual-scene-evidence[open]")).toContainText(scene.frames[2].evidence);

  const play = figure.locator(".inline-visual-scene-play");
  await play.click();
  await expect(buttons.nth(0)).toHaveAttribute("aria-pressed", "true");
  await expect(buttons.nth(1)).toHaveAttribute("aria-pressed", "true", {timeout: 5000});
  await play.click();
  await page.waitForTimeout(3200);
  await expect(buttons.nth(1)).toHaveAttribute("aria-pressed", "true");
  await play.click();
  await expect(buttons.nth(2)).toHaveAttribute("aria-pressed", "true", {timeout: 5000});
  await expect(play).toHaveAttribute("aria-label", "\u64ad\u653e\u52a8\u6001\u56fe\u89e3");
  await figure.locator(".inline-visual-scene-evidence summary").click();
  await figure.screenshot({ path: test.info().outputPath("scene-desktop.png"), animations: "disabled" });
  await page.setViewportSize({width:375,height:812});
  await expect(figure).toBeVisible();
  expect(await figure.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  await figure.screenshot({ path: test.info().outputPath("scene-mobile.png"), animations: "disabled" });
  expect(await math.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  await expect(math.locator(".inline-visual-scene-timeline .katex")).toHaveCount(3);
  await math.screenshot({path:test.info().outputPath("scene-math-mobile.png"),animations:"disabled"});
  expect(await reaction.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  await expect(reaction.locator("[data-direction-choice]")).toHaveText(["→","←","="]);
  await reaction.screenshot({path:test.info().outputPath("scene-direction-mobile.png"),animations:"disabled"});
  // Both tracks share the same playhead; no independent timers or fabricated motion.
  const steps = page.locator(".inline-visual", {has:page.locator(".inline-visual-step-playback")});
  const stepPlay = steps.locator(".inline-visual-scene-play");
  const stepButtons = steps.locator(".inline-visual-controls button");
  await expect(stepButtons.nth(1)).toHaveAttribute("aria-pressed","true");
  await stepPlay.click();
  await expect(stepButtons.nth(0)).toHaveAttribute("aria-pressed","true");
  await expect(steps.locator("[data-edge='0-2']")).toHaveCount(2);
  await expect(stepButtons.nth(1)).toHaveAttribute("aria-pressed","true",{timeout:5000});
  await stepPlay.click();
  await page.waitForTimeout(3200);
  await expect(stepButtons.nth(1)).toHaveAttribute("aria-pressed","true");
  await stepPlay.click();
  await expect(stepButtons.nth(2)).toHaveAttribute("aria-pressed","true",{timeout:5000});
  await expect(steps.locator('[data-track="1"] [data-edge="1-2"]')).toHaveCount(1);
  await expect(steps.locator('[data-track="2"] [data-edge="1-1"]')).toHaveCount(1);
  await expect(stepPlay).toHaveAttribute("aria-label","播放指针步骤");
  await steps.screenshot({ path: test.info().outputPath("steps-playback.png"), animations:"disabled" });
  await page.emulateMedia({reducedMotion:"reduce"});
  await expect(reaction.locator("[data-direction-path='left']")).toHaveCSS("animation-name","none");
  await expect(play).toHaveCount(0);
  await expect(stepPlay).toHaveCount(0);
  await buttons.nth(2).press("Home");
  await expect(buttons.nth(0)).toHaveAttribute("aria-pressed", "true");
  await buttons.nth(1).click();
  await expect(known.locator(".inline-visual-scene-arrive")).toHaveCSS("animation-name", "none");
});
