import { expect, test, type APIRequestContext, type Locator, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";

async function version(request: APIRequestContext, kind: "video" | "document", fileId: string, style: string) {
  const response = await request.post(`/api/v1/${kind}s/${fileId}/analyses`, { data: { note_style: style } });
  expect(response.status()).toBe(202);
  const { task_id } = await response.json();
  const endpoint = kind === "video" ? "/api/v1/tasks" : "/api/v1/document-tasks";
  await expect.poll(async () => (await (await request.get(`${endpoint}/${task_id}`)).json()).status,
    { timeout: 20000 }).toBe("succeeded");
  return task_id as string;
}

async function loaded(container: Locator) {
  const svg = container.locator(".mind-map-viewport svg");
  await expect(svg).toBeVisible({ timeout: 12000 });
  await expect(svg).toContainText("关键概念");
  return svg;
}

async function downloadPNG(page: Page, dialog: Locator, title: string) {
  const image = dialog.getByRole("img");
  const link = dialog.getByRole("link", { name: "下载 PNG", exact: true });
  await expect(image).toBeVisible();
  await expect.poll(() => image.evaluate((element: HTMLImageElement) => element.complete && element.naturalWidth > 0)).toBe(true);
  await expect(link).toHaveAttribute("href", /^(blob:|data:image\/png)/);
  const pending = page.waitForEvent("download");
  await link.click();
  const download = await pending;
  expect(download.suggestedFilename()).toBe(`${title} 思维导图.png`);
  const bytes = readFileSync((await download.path())!);
  expect(bytes.subarray(0, 8)).toEqual(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]));
  expect(bytes.length).toBeGreaterThan(1000);
  expect([bytes.readUInt32BE(16), bytes.readUInt32BE(20)]).toEqual(
    await image.evaluate((element: HTMLImageElement) => [element.naturalWidth, element.naturalHeight]));
  return bytes;
}

for (const kind of ["video", "document"] as const) {
  test(`${kind} 交互导图延迟加载，按版本生成、浏览和导出`, async ({ page, request }) => {
    test.setTimeout(90000);
    expect((await (await request.get("/__test__/identity")).json()).fake_services_used).toBe(true);
    const suffix = randomUUID();
    const model = `e2e-mind-map-held-${suffix}`;
    const profilePath = `/__test__/mind-maps/profiles?model=${model}`;
    const profiles = await request.post(profilePath);
    expect(profiles.ok()).toBe(true);
    const { active, selected, invalid } = await profiles.json();
    const video = kind === "video";
    let id: string | undefined;
    try {
      const upload = await request.post(`/api/v1/${kind}s`, { multipart: { file: video ? {
        name: `mind-map-${suffix}.mp4`, mimeType: "video/mp4",
        buffer: Buffer.concat([readFileSync(process.env.E2E_VIDEO_PATH!), Buffer.from(suffix)]),
      } : { name: `mind-map-${suffix}.txt`, mimeType: "text/plain",
        buffer: Buffer.from(`学习笔记说明关键概念和适用条件。以下是例子和应当保留的限制。${suffix}`) } } });
      expect(upload.status()).toBe(201);
      id = (await upload.json()).id as string;
      const previous = await version(request, kind, id, "concise");
      const latest = await version(request, kind, id, "detailed");
      const root = `/api/v1/note-mind-maps/${kind}`;
      const treePath = `${root}/${latest}/tree`;
      const treeRequests: string[] = [];
      page.on("request", req => { if (new URL(req.url()).pathname.endsWith("/tree")) treeRequests.push(req.url()); });
      await page.goto(`/#summary/${id}`);
      const panel = page.locator(`#${kind}-notes`);
      const menu = page.getByRole("button", { name: "版本与导出" });
      const menuActions = page.locator(".reader-menu");
      const mapActions = menuActions.locator(".panel-header > button");
      const generate = { name: "生成思维导图", exact: true };
      const replace = { name: "重新生成思维导图", exact: true };
      const overviewMap = panel.locator(".overview > .summary-tags + .note-mind-map");
      const conciseMap = panel.locator(".note-title + .note-mind-map");
      const toggle = overviewMap.getByRole("button", { name: "思维导图", exact: true });
      const inlineGenerate = overviewMap.getByRole("button", generate);
      const fullScreen = overviewMap.getByRole("button", { name: "全屏查看", exact: true });
      await expect(toggle).toHaveAttribute("aria-expanded", "false");
      await expect(inlineGenerate).toBeVisible();
      await expect(mapActions).toHaveCount(video ? 0 : 1);
      await inlineGenerate.click();
      const setup = page.getByRole("dialog", generate);
      const picker = setup.getByRole("combobox", { name: "API 配置" });
      await expect(picker).toHaveValue(active);
      await expect(setup.getByRole("combobox")).toHaveCount(1);
      await picker.selectOption(selected);
      const sent = page.waitForRequest(req => req.method() === "POST" && req.url().endsWith(`${root}/${latest}`));
      await setup.getByRole("button", { name: "开始生成" }).click();
      expect((await sent).postDataJSON()).toEqual({ llm_profile_id: selected, replace_existing: false });
      await expect(setup).toBeHidden();
      await expect(overviewMap.getByRole("status")).toHaveText("正在生成思维导图…");
      await expect(inlineGenerate).toBeHidden();
      await page.reload();
      await expect(toggle).toHaveAttribute("aria-expanded", "false");
      await expect(overviewMap.getByRole("status")).toHaveText("正在生成思维导图…");
      await menu.click();
      await menuActions.getByRole("button", { name: "上一份笔记" }).click();
      await expect(conciseMap.getByRole("button", generate)).toBeEnabled();
      await expect(conciseMap.locator(".mind-map-viewport")).toHaveCount(0);
      await menu.click();
      await menuActions.getByRole("button", { name: "最新笔记" }).click();
      await expect(overviewMap.getByRole("status")).toHaveText("正在生成思维导图…");
      expect((await request.post(`/__test__/mind-maps/release?model=${model}`)).ok()).toBe(true);
      await expect(fullScreen).toBeEnabled({ timeout: 12000 });
      await expect(toggle).toHaveAttribute("aria-expanded", "false");
      expect(treeRequests).toHaveLength(0);
      const revision = (await (await request.get(`${root}/${latest}`)).json()).map_revision;
      expect(revision).toEqual(expect.any(String));

      // 从收起状态进入全屏不会展开正文中的导图。
      const firstTree = page.waitForResponse(response => new URL(response.url()).pathname === treePath && response.ok());
      await fullScreen.click();
      const tree = await (await firstTree).json();
      expect(tree).toMatchObject({ topic: expect.any(String), branches: expect.any(Array) });
      expect(tree.branches[0].children[0]).toMatchObject({ title: "概念辨析", sections: expect.arrayContaining([1]),
        children: expect.arrayContaining([expect.objectContaining({ title: "区分条件和结论" })]) });
      const preview = page.getByRole("dialog", { name: "思维导图", exact: true });
      await loaded(preview);
      expect(await preview.boundingBox()).toEqual({ x: 0, y: 0, ...page.viewportSize()! });
      await preview.getByRole("button", { name: "关闭思维导图" }).click();
      await expect(preview).toBeHidden();
      await expect(toggle).toHaveAttribute("aria-expanded", "false");
      await toggle.click();
      await expect(toggle).toHaveAttribute("aria-expanded", "true");
      const svg = await loaded(overviewMap);
      const viewport = overviewMap.locator(".mind-map-viewport");
      await overviewMap.getByRole("button", { name: "适应窗口", exact: true }).click();
      await viewport.hover();
      const inactive = await svg.getAttribute("viewBox");
      await page.mouse.wheel(0, -100);
      await expect(svg).toHaveAttribute("viewBox", inactive!);
      const branch = overviewMap.getByRole("button", { name: "关键概念", exact: true });
      await expect(branch).toHaveAttribute("aria-expanded", "false");
      await expect(svg).not.toContainText("概念辨析");
      if (video && test.info().project.name === "desktop-1280") {
        await overviewMap.screenshot({ path: test.info().outputPath("mind-map-overview.png") });
      }
      await branch.click();
      await expect(branch).toHaveAttribute("aria-expanded", "true");
      const concept = overviewMap.getByRole("button", { name: "概念辨析", exact: true });
      await expect(concept).toHaveAttribute("aria-expanded", "false");
      await expect(svg).not.toContainText("区分条件和结论");
      const dividers = svg.locator(".mind-map-divider");
      await expect(dividers).toHaveCount(0);
      await concept.press("Enter");
      await expect(svg).toContainText("区分条件和结论");
      await expect(dividers).toHaveCount(1);
      await expect(svg).not.toContainText("保留上下标与反应条件");
      await toggle.click();
      await expect(svg).toHaveCount(0);
      await toggle.click();
      await expect(concept).toHaveAttribute("aria-expanded", "true");
      await branch.click();
      await expect(branch).toHaveAttribute("aria-expanded", "false");
      await expect(concept).toHaveCount(0);
      await expect(dividers).toHaveCount(0);
      await branch.click();
      await expect(concept).toHaveAttribute("aria-expanded", "false");
      expect(treeRequests).toHaveLength(1);
      await overviewMap.getByRole("button", { name: "全部展开", exact: true }).click();
      await expect(svg).toContainText("区分条件和结论");
      await expect(svg).toContainText("预留一个空位");
      const lastLine = svg.locator("text").filter({ hasText: "学习笔记要点" }).locator("tspan").last();
      await expect(lastLine).toHaveText(/.+边界$/);
      await expect(svg.locator("tspan").filter({ hasText: "Chatelier" })).toBeVisible();
      await expect(svg.locator("text").filter({ hasText: "Chatelier" }).locator("tspan").last()).toHaveText(/移动$/);
      await expect(svg).toContainText("2H2+O2→2H2O");
      const formula = svg.locator("text").filter({ hasText: "CaCO" });
      await expect(formula.locator("tspan").filter({ hasText: "CaCO" })).toBeVisible();
      const runs = await formula.locator("tspan").evaluateAll(spans => spans.map(span => ({
        text: span.textContent, x: Number(span.getAttribute("x")), y: Number(span.getAttribute("y")),
      })));
      const base = runs.find(run => run.text?.includes("SO"))!;
      const sub = runs.find(run => run.text === "4")!;
      const sup = runs.find(run => run.text === "2−")!;
      expect(sub.x).toBe(sup.x);
      expect(sub.y).toBeGreaterThan(base.y);
      expect(sup.y).toBeLessThan(base.y);
      await expect(svg).toContainText("末尾文字被裁剪的问题");

      // 点击画布后再接管滚轮，工具栏缩放和拖动也会改变视口。
      await overviewMap.getByRole("button", { name: "适应窗口", exact: true }).click();
      const beforeWheel = await svg.getAttribute("viewBox");
      await viewport.click({ position: { x: 20, y: 20 } });
      await page.mouse.wheel(0, -120);
      await expect(svg).not.toHaveAttribute("viewBox", beforeWheel!);
      for (const name of ["放大", "缩小"]) {
        const before = await svg.getAttribute("viewBox");
        await overviewMap.getByRole("button", { name, exact: true }).click();
        await expect(svg).not.toHaveAttribute("viewBox", before!);
      }
      const beforeDrag = await svg.getAttribute("viewBox");
      const box = (await viewport.boundingBox())!;
      await page.mouse.move(box.x + 20, box.y + 20);
      await page.mouse.down();
      await page.mouse.move(box.x + 65, box.y + 55, { steps: 5 });
      await page.mouse.up();
      await expect(svg).not.toHaveAttribute("viewBox", beforeDrag!);
      await overviewMap.getByRole("button", { name: "适应窗口", exact: true }).click();
      await overviewMap.getByRole("button", { name: "全部收起", exact: true }).click();
      await expect(branch).toHaveAttribute("aria-expanded", "false");
      await expect(svg).not.toContainText("队列");
      const node = (name: string) => overviewMap.getByRole("button", { name, exact: true });
      await node("线性结构").click();
      await expect(svg).toContainText("队列");
      await expect(svg).not.toContainText("先进先出");
      await node("队列").click();
      await expect(svg).toContainText("先进先出");
      await expect(svg).not.toContainText("预留一个空位");
      await node("循环队列").click();
      await expect(svg).toContainText("预留一个空位");
      await expect(svg).not.toContainText("后进先出");
      await expect(node("线性结构")).toBeInViewport();
      await expect(svg.getByText("预留一个空位", { exact: true }).first()).toBeInViewport();
      if (video && test.info().project.name === "desktop-1280") {
        await overviewMap.screenshot({ path: test.info().outputPath("mind-map-detail.png") });
      }
      const title = (await panel.locator(".overview > h3").innerText()).trim();
      await overviewMap.getByRole("button", { name: "导出图片", exact: true }).click();
      const exporting = page.getByRole("dialog", { name: "导出思维导图", exact: true });
      await expect(exporting.getByRole("radio", { name: "完整导图", exact: true })).toBeChecked();
      const complete = await downloadPNG(page, exporting, title);
      const completePreview = await exporting.getByRole("img").getAttribute("src");
      await exporting.getByRole("radio", { name: "当前展开状态", exact: true }).check();
      await expect(exporting.getByRole("img")).not.toHaveAttribute("src", completePreview!);
      const collapsed = await downloadPNG(page, exporting, title);
      expect(collapsed.equals(complete)).toBe(false);
      expect(collapsed.readUInt32BE(20)).toBeLessThan(complete.readUInt32BE(20));
      if (video && test.info().project.name === "desktop-1280") {
        await test.info().attach("完整导图", { body: complete, contentType: "image/png" });
        await test.info().attach("折叠导图", { body: collapsed, contentType: "image/png" });
      }
      await page.keyboard.press("Escape");
      await expect(exporting).toBeHidden();
      await fullScreen.scrollIntoViewIfNeeded();
      const readingPosition = await page.evaluate(() => window.scrollY);
      await fullScreen.click();
      await loaded(preview);
      await expect(preview.getByRole("button", { name: "循环队列", exact: true })).toHaveAttribute("aria-expanded", "true");
      await preview.getByRole("button", { name: "全部展开", exact: true }).click();
      if (video && test.info().project.name === "desktop-1280") {
        await page.screenshot({ path: test.info().outputPath("mind-map-fullscreen-desktop.png") });
      }
      await preview.getByRole("button", { name: "关闭思维导图" }).click();
      await expect(toggle).toHaveAttribute("aria-expanded", "true");
      await expect(branch).toHaveAttribute("aria-expanded", "true");
      expect(await page.evaluate(() => window.scrollY)).toBeCloseTo(readingPosition, 0);
      if (test.info().project.name === "desktop-1280") {
        await page.getByRole("button", { name: "切换到暗色模式" }).click();
        await overviewMap.screenshot({ path: test.info().outputPath("mind-map-dark.png") });
        await page.getByRole("button", { name: "切换到亮色模式" }).click();
      }
      const readsBeforeReload = treeRequests.length;
      await page.reload();
      await expect(toggle).toHaveAttribute("aria-expanded", "false");
      await expect(overviewMap.locator(".mind-map-viewport")).toHaveCount(0);
      expect(treeRequests).toHaveLength(readsBeforeReload);

      const statusPattern = `**${root}/${latest}`;
      await page.route(statusPattern, route => route.fulfill({ json: { status: "outdated", map_revision: null, error: null } }));
      await page.reload();
      await expect(overviewMap.getByRole("status")).toContainText("旧版导图不支持逐层展开");
      await expect(fullScreen).toHaveCount(0);
      await overviewMap.getByRole("button", replace).click();
      await expect(page.getByRole("dialog", replace)).toBeVisible();
      await page.keyboard.press("Escape");
      expect(treeRequests).toHaveLength(readsBeforeReload);
      await page.unroute(statusPattern);
      await page.reload();
      await expect(fullScreen).toBeEnabled();

      // 重新生成失败不影响已有导图。
      if (video) await toggle.click();
      if (!video) await menu.click();
      await (video ? overviewMap : menuActions).getByRole("button", replace).click();
      const regenerate = page.getByRole("dialog", replace);
      await regenerate.getByRole("combobox").selectOption(invalid);
      await regenerate.getByRole("button", { name: "开始生成" }).click();
      const retryGenerate = overviewMap.getByRole("button", { name: "重试生成" });
      await expect(retryGenerate).toBeVisible();
      await expect(fullScreen).toBeEnabled();
      await page.reload();
      await expect(retryGenerate).toBeVisible();
      expect((await (await request.get(`${root}/${latest}`)).json()).map_revision).toBe(revision);
      await menu.click();
      await menuActions.getByRole("button", { name: "上一份笔记" }).click();
      await expect(conciseMap.getByRole("button", { name: "思维导图", exact: true })).toHaveAttribute("aria-expanded", "false");
      if (!video) await menu.click();
      await (video ? conciseMap : menuActions).getByRole("button", generate).click();
      await setup.getByRole("button", { name: "开始生成" }).click();
      await expect(conciseMap.getByRole("button", { name: "全屏查看", exact: true })).toBeEnabled({ timeout: 12000 });
      const olderTree = page.waitForResponse(response => new URL(response.url()).pathname === `${root}/${previous}/tree` && response.ok());
      await conciseMap.getByRole("button", { name: "思维导图", exact: true }).click();
      await olderTree;
      await loaded(conciseMap);
      const mapTitle = conciseMap.getByRole("button", { name: "思维导图", exact: true });
      const subheading = panel.locator(".note-markdown[data-density=body] h2").first();
      const body = panel.locator(".timeline .chapter-meta").first();
      const typography = (element: Element) => {
        const style = getComputedStyle(element);
        return [style.fontFamily, style.fontSize, style.fontWeight, style.lineHeight, style.color];
      };
      const size = page.viewportSize()!;
      for (const width of [1920, size.width, 686, 375]) {
        await page.setViewportSize({ ...size, width });
        expect(await mapTitle.evaluate(typography)).toEqual(await subheading.evaluate(typography));
        const mapBox = (await conciseMap.boundingBox())!;
        const bodyBox = (await body.boundingBox())!;
        expect([mapBox.x, mapBox.width]).toEqual([bodyBox.x, bodyBox.width]);
        if (width === 1920) expect(bodyBox.width).toBe(42 * 17);
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
        if (video && test.info().project.name === "desktop-1280") {
          await mapTitle.evaluate(element => element.scrollIntoView({ block: "center" }));
          await page.screenshot({ path: test.info().outputPath(`mind-map-heading-${width}.png`), animations: "disabled" });
        }
      }
      await page.setViewportSize(size);
      await menu.click();
      await menuActions.getByRole("button", { name: "最新笔记" }).click();
      await expect(toggle).toHaveAttribute("aria-expanded", "false");

      // 读取导图失败时可重试，已保存的版本仍在。
      const treePattern = `**${treePath}*`;
      await page.route(treePattern, route => route.fulfill({ status: 503,
        json: { error: { message: "读取失败", error_id: "test-mind-map-tree", log_saved: true } } }));
      await toggle.click();
      await expect(overviewMap.getByText("思维导图读取失败。", { exact: true })).toBeVisible();
      await page.unroute(treePattern);
      await overviewMap.getByRole("button", { name: "重新读取", exact: true }).click();
      await loaded(overviewMap);
      await page.setViewportSize({ width: 375, height: 800 });
      if (!video) await menu.click();
      const view = video ? fullScreen : menuActions.getByRole("button", { name: "查看思维导图" });
      if (!video) await expect(view).toBeInViewport();
      await view.click();
      await loaded(preview);
      expect(await preview.boundingBox()).toEqual({ x: 0, y: 0, ...page.viewportSize()! });
      await expect(preview.getByRole("button", { name: "全部收起", exact: true })).toBeDisabled();
      for (const name of ["线性结构", "队列", "循环队列"]) {
        await preview.getByRole("button", { name, exact: true }).click();
      }
      await expect(preview.getByText("预留一个空位", { exact: true }).first()).toBeInViewport();
      if (video && test.info().project.name === "desktop-1280") {
        await page.screenshot({ path: test.info().outputPath("mind-map-mobile-detail.png") });
      }
      await preview.getByRole("button", { name: "全部收起", exact: true }).click();
      await expect(preview.getByRole("button", { name: "全部展开", exact: true })).toBeInViewport();
      await preview.getByRole("button", { name: "全部展开", exact: true }).click();
      for (const name of ["全部收起", "放大", "缩小", "适应窗口", "导出图片", "关闭思维导图"]) {
        await expect(preview.getByRole("button", { name, exact: true })).toBeInViewport();
      }
      if (video && test.info().project.name === "desktop-1280") {
        await page.screenshot({ path: test.info().outputPath("mind-map-mobile.png") });
        const mobileSvg = preview.locator(".mind-map-viewport svg");
        const bounds = (await mobileSvg.boundingBox())!;
        const viewWidth = () => mobileSvg.evaluate((el: SVGSVGElement) => el.viewBox.baseVal.width);
        const initial = await viewWidth();
        const touch = await page.context().newCDPSession(page);
        const fingers = (x: number) => [0, 1].map(id => ({ id, x: bounds.x + 160 + (id ? x : -x), y: bounds.y + 15 }));
        await touch.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: fingers(50) });
        await touch.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: fingers(100) });
        await touch.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
        await touch.detach();
        await expect.poll(viewWidth).toBeLessThan(initial);
      }
      await page.keyboard.press("Escape");
      await expect(preview).toBeHidden();
      if (!video) await menu.click();
      await (video ? retryGenerate : menuActions.getByRole("button", replace)).click();
      await expect(regenerate.getByRole("combobox")).toBeInViewport();
      await expect(regenerate.getByRole("button", { name: "开始生成" })).toBeInViewport();
      if (video && test.info().project.name === "desktop-1280") {
        await page.screenshot({ path: test.info().outputPath("mind-map-setup-mobile.png") });
      }
      await page.keyboard.press("Escape");

      let status = 200;
      let polls = 0;
      await page.route(`**${root}/${latest}`, route => {
        if (route.request().method() !== "GET") return route.fallback();
        polls++;
        return route.fulfill({ status, json: status === 200
          ? { status: "generating", map_revision: revision, error: null }
          : { error: { message: "读取失败", error_id: "test-mind-map-status", log_saved: true } } });
      });
      await page.clock.install();
      await page.reload();
      await expect(overviewMap.getByText("正在生成思维导图…")).toBeVisible();
      const readError = overviewMap.getByText("思维导图状态读取失败。");
      status = 503;
      await page.clock.runFor(1300);
      await expect(readError).toBeVisible();
      await expect(fullScreen).toBeEnabled();
      status = 200;
      const recovered = page.waitForResponse(response => response.url().endsWith(`${root}/${latest}`) && response.ok());
      await page.clock.runFor(4100);
      await recovered;
      await expect(readError).toBeHidden();
      await expect(overviewMap.getByText("正在生成思维导图…")).toBeVisible();
      await fullScreen.click();
      await loaded(preview);
      status = video ? 409 : 404;
      await page.clock.runFor(1300);
      await expect(preview).toBeHidden();
      await expect(overviewMap.getByRole("status")).toHaveText("当前笔记版本已不可用，请切换版本或刷新页面");
      await expect(overviewMap.getByRole("button")).toHaveCount(0);
      await expect(mapActions).toHaveCount(0);
      await expect(body).toBeVisible();
      const stoppedAt = polls;
      await page.clock.runFor(8200);
      expect(polls).toBe(stoppedAt);
      await menu.click();
      await menuActions.getByRole("button", { name: "上一份笔记" }).click();
      await expect(conciseMap.getByRole("button", { name: "思维导图", exact: true })).toHaveAttribute("aria-expanded", "false");
      await conciseMap.getByRole("button", { name: "思维导图", exact: true }).click();
      await loaded(conciseMap);
    } finally {
      await request.post(`/__test__/mind-maps/release?model=${model}`);
      if (id) await request.delete(`/api/v1/${kind}s/${id}`);
      await request.delete(profilePath);
    }
  });
}
