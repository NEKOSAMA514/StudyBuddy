import { test, expect, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";

test.beforeEach(async ({ request }) => {
  expect((await (await request.get("/__test__/identity")).json()).fake_services_used).toBe(true);
  await request.put("/api/v1/settings/model", { data: { token: "fake-preview" } });
  await request.put("/api/v1/settings/note-style", { data: { note_style: "detailed", summary_prompt: "", input_text_limit: 25000 } });
});

async function upload(page: Page, suffix: string) {
  const response = await page.request.post("/api/v1/videos", { multipart: { file: {
    name: "预估课程.mp4", mimeType: "video/mp4",
    buffer: Buffer.concat([readFileSync(suffix === "ready" ? `${process.env.E2E_MEDIA_DIR}/sample-vp9.mp4` : process.env.E2E_VIDEO_PATH!), Buffer.from(`${suffix}-${test.info().project.name}`)]),
  } } });
  expect(response.ok()).toBe(true);
  return response.json();
}

async function open(page: Page, id: string) {
  await page.goto(`/#summary/${id}`);
  await page.getByRole("button", { name: /^(开始处理|重新生成笔记)$/ }).click();
  return page.getByRole("dialog", { name: /^(重新)?生成笔记$/ });
}

test("视频默认识别画面文字，关闭后预估和提交都使用本次选择", async ({ page }) => {
  const video = await upload(page, "no-ocr");
  const dialog = await open(page, video.id);
  const toggle = dialog.getByRole("checkbox", { name: "识别画面文字（OCR）" });
  await expect(toggle).toBeChecked();
  const model = dialog.getByRole("combobox", { name: "OCR 模型" });
  await expect(model).toBeVisible();
  const info = dialog.getByRole("button", { name: "语音识别模型说明" });
  await info.click();
  await expect(info).toHaveAttribute("aria-expanded", "true");
  await expect(dialog.getByText("提取课件、板书和屏幕文字")).toHaveCount(0);
  const preview = page.waitForResponse(r => r.url().includes("/analysis-preview?") &&
    new URL(r.url()).searchParams.get("ocr_enabled") === "false");
  await toggle.uncheck();
  expect((await preview).ok()).toBe(true);
  await expect(model).toHaveCount(0);
  const submitted = page.waitForResponse(r => r.url().endsWith("/analyses") && r.request().method() === "POST");
  let posts = 0;
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route(`**/videos/${video.id}/analyses`, async route => {
    if (route.request().method() === "POST") { posts++; await held; }
    await route.continue();
  });
  const generate = dialog.getByRole("button", { name: "生成笔记", exact: true });
  await generate.focus();
  await page.keyboard.press("Enter");
  try {
    await expect(dialog.getByRole("button", { name: "正在提交…" })).toBeDisabled();
    await page.keyboard.press("Enter");
    await page.keyboard.press("Escape");
    await expect(dialog).toBeVisible();
    await expect(dialog.getByRole("button", { name: "取消", exact: true })).toBeDisabled();
  } finally { release(); }
  const response = await submitted;
  expect(posts).toBe(1);
  expect(response.status()).toBe(202);
  expect(response.request().postDataJSON().ocr_enabled).toBe(false);
});

test("未识别提示、已有材料字符与段数，打开预估不创建任务", async ({ page }) => {
  const video = await upload(page, "ready");
  let dialog = await open(page, video.id);
  await expect(dialog.locator(".video-analysis-preview")).toBeEmpty();
  expect(await (await page.request.get(`/api/v1/videos/${video.id}/analyses`)).json()).toEqual([]);
  await dialog.getByRole("button", { name: "取消", exact: true }).click();
  const created = await (await page.request.post(`/api/v1/videos/${video.id}/analyses`)).json();
  await expect.poll(async () => (await (await page.request.get(`/api/v1/tasks/${created.task_id}`)).json()).status).toBe("succeeded");
  // 任务由测试 API 在页外创建；刷新资料后从已生成笔记的真实入口打开。
  await page.reload();
  await page.getByRole("button", { name: "重新生成笔记", exact: true }).click();
  dialog = page.getByRole("dialog", { name: "重新生成笔记", exact: true });
  const preview = await (await page.request.get(`/api/v1/videos/${video.id}/analysis-preview`)).json();
  await expect(dialog.locator(".video-analysis-preview")).toContainText(`${preview.character_count.toLocaleString()} 字符 · 预计 ${preview.estimated_segments} 段`);
  await expect(dialog.getByRole("region", { name: "资料信息" })).not.toContainText("字符");
  await expect(dialog.getByRole("button", { name: "重新生成", exact: true })).toBeEnabled();
  await expect(dialog.getByText("根据已有识别内容估算。")).toBeHidden();
  await dialog.getByRole("button", { name: "材料预估说明" }).click();
  await expect(dialog.getByText("根据已有识别内容估算。")).toBeVisible();
  const versions = await (await page.request.get(`/api/v1/videos/${video.id}/analyses`)).json();
  expect(versions).toHaveLength(1);
});

test("确认页在五种宽度下仅正文滚动，固定操作可见，Escape 返回原入口", async ({ page }) => {
  const video = await upload(page, "setup-layout");
  const dialog = await open(page, video.id);
  await expect(dialog).toHaveAccessibleName("生成笔记");
  await expect(dialog.getByRole("button", { name: "生成笔记", exact: true })).toBeEnabled();
  const source = dialog.getByRole("region", { name: "资料信息" });
  await expect(source.locator(".file-cover")).toBeVisible();
  await expect(source.getByTitle("预估课程.mp4", { exact: true })).toBeVisible();
  await expect(source).toContainText("视频 · ");
  const cover = await source.locator(".file-cover").boundingBox();
  expect(cover!.width).toBeGreaterThanOrEqual(112);
  expect(cover!.width / cover!.height).toBeCloseTo(16 / 9, 1);
  const body = dialog.locator(".generation-body");
  for (const width of [320, 375, 598, 887, 1280]) {
    await page.setViewportSize({ width, height: width < 600 ? 568 : 871 });
    for (const theme of ["light", "dark"]) {
      await page.locator("html").evaluate((el, value) => el.setAttribute("data-theme", value), theme);
      await body.evaluate(el => { el.scrollTop = 0; });
      await expect(dialog.getByRole("heading", { name: "生成笔记" })).toBeInViewport({ ratio: 1 });
      for (const name of ["模型设置", "取消", "生成笔记"]) {
        await expect(dialog.getByRole("button", { name, exact: true })).toBeInViewport({ ratio: 1 });
      }
      const speech = await dialog.getByLabel("语音识别模型", { exact: true }).boundingBox();
      const ocr = await dialog.getByLabel("OCR 模型", { exact: true }).boundingBox();
      expect(ocr!.x).toBeCloseTo(speech!.x, 0);
      expect(ocr!.width).toBeCloseTo(speech!.width, 0);
      const labels = await dialog.locator(".recognition-row > span").evaluateAll(rows =>
        rows.map(row => {
          const text = document.createRange();
          text.selectNodeContents(row.lastChild!);
          return { icon: row.querySelector("svg")!.getBoundingClientRect().x, text: text.getBoundingClientRect().x };
        }));
      expect(labels).toHaveLength(2);
      expect(labels[1]).toEqual(labels[0]);
      await page.screenshot({ path: test.info().outputPath(`setup-${width}-${theme}.png`), animations: "disabled" });
      const actions = dialog.locator(".generation-actions");
      const before = await actions.boundingBox();
      const scrolled = await body.evaluate(el => {
        el.scrollTop = el.scrollHeight;
        return { top: el.scrollTop, overflowX: el.scrollWidth - el.clientWidth };
      });
      if (width < 600) expect(scrolled.top).toBeGreaterThan(0);
      expect(scrolled.overflowX).toBeLessThanOrEqual(1);
      expect(await actions.boundingBox()).toEqual(before);
      expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth && el.scrollTop === 0)).toBe(true);
    }
  }
  await dialog.getByRole("button", { name: "取消", exact: true }).focus();
  await page.keyboard.press("Tab");
  const submit = dialog.getByRole("button", { name: "生成笔记", exact: true });
  await expect(submit).toBeFocused();
  await expect(submit).toHaveCSS("outline-style", "solid");
  const primary = await dialog.getByRole("button", { name: "模型设置", exact: true }).evaluate(el => getComputedStyle(el).color);
  await expect(submit).toHaveCSS("outline-color", primary);
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole("button", { name: "开始处理", exact: true })).toBeFocused();
  expect(await (await page.request.get(`/api/v1/videos/${video.id}/analyses`)).json()).toEqual([]);
});

test("切换风格和API重新估算，迟到响应不覆盖新选择，失败不阻止提交", async ({ page }) => {
  const video = await upload(page, "race");
  const created = await (await page.request.post("/api/v1/settings/model/profiles", { data: {
    name: "另一连接", token: "fake-preview-second",
  } })).json();
  const profile = created.profiles.at(-1);
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  let first = true;
  await page.route(`**/videos/${video.id}/analysis-preview?*`, async route => {
    const params = new URL(route.request().url()).searchParams;
    if (params.get("note_style") === "detailed" && first) {
      first = false;
      await held;
      await route.fulfill({ json: { character_count: 111, estimated_segments: 9, reason: null } }).catch(() => {});
    } else {
      await route.fulfill({ json: { character_count: 20000, estimated_segments: 2, reason: null } });
    }
  });
  const dialog = await open(page, video.id);
  await expect(dialog.locator(".video-analysis-preview")).toContainText("正在检查已有识别材料");
  const detailed = dialog.getByRole("radio", { name: "详尽笔记" });
  await expect(detailed).toBeChecked();
  await detailed.focus();
  await page.keyboard.press("ArrowLeft");
  await expect(dialog.getByRole("radio", { name: "简洁笔记" })).toBeChecked();
  await expect(dialog.locator(".video-analysis-preview")).toContainText("20,000 字符 · 预计 2 段");
  release();
  const reloaded = page.waitForResponse(r => r.url().includes("/analysis-preview?") && new URL(r.url()).searchParams.get("llm_profile_id") === profile.id);
  await dialog.getByLabel("API 配置").selectOption(profile.id);
  await reloaded;
  await expect(dialog.locator(".video-analysis-preview")).toContainText("20,000 字符 · 预计 2 段");
  await expect(dialog.locator(".video-analysis-preview")).not.toContainText("111 字符");
  await page.unroute(`**/videos/${video.id}/analysis-preview?*`);
  await page.route(`**/videos/${video.id}/analysis-preview?*`, route => route.fulfill({ status: 503, json: { message: "预估读取失败" } }));
  await dialog.getByRole("radio", { name: "详尽笔记" }).check();
  await expect(dialog.locator(".video-analysis-preview")).toContainText("暂无法读取材料规模");
  await expect(dialog.getByRole("button", { name: "生成笔记", exact: true })).toBeEnabled();
  await dialog.getByRole("button", { name: "取消", exact: true }).click();
  await page.request.delete(`/api/v1/settings/model/profiles/${profile.id}`);
});

test("模型配置失败可在原弹窗重新加载，恢复前不创建任务", async ({ page }) => {
  const video = await upload(page, "retry-config");
  let failures = 1;
  await page.route("**/api/v1/settings/model/profiles", route => failures-- > 0
    ? route.fulfill({ status: 503, json: { error: { error_id: "test-503", log_saved: true, message: "配置暂时不可用" } } })
    : route.continue());
  const dialog = await open(page, video.id);
  const submit = dialog.getByRole("button", { name: "生成笔记", exact: true });
  await expect(dialog.getByRole("status")).toContainText("模型配置加载失败");
  await expect(submit).toBeDisabled();
  const retry = dialog.getByRole("button", { name: "重新加载", exact: true });
  await retry.focus();
  await page.keyboard.press("Enter");
  await expect(dialog.getByRole("combobox", { name: "API 配置" })).toBeVisible();
  await expect(submit).toBeEnabled();
  await expect(retry).toHaveCount(0);
  expect(await (await page.request.get(`/api/v1/videos/${video.id}/analyses`)).json()).toEqual([]);
});

test("缺少密钥有设置入口，取消配置不提交分析或修改默认值", async ({ page }) => {
  const video = await upload(page, "missing-key");
  await page.route("**/api/v1/settings/model/profiles", route => route.fulfill({ json: {
    active_id: "unconfigured", profiles: [{ id: "unconfigured", name: "未配置连接", model: "example-model", has_token: false }],
  } }));
  const writes: string[] = [];
  page.on("request", req => { if (["PUT", "PATCH", "POST"].includes(req.method()) &&
    (/\/settings\//.test(req.url()) || req.url().endsWith("/analyses"))) writes.push(req.url()); });
  const dialog = await open(page, video.id);
  await expect(dialog.getByRole("button", { name: "生成笔记", exact: true })).toBeDisabled();
  await expect(dialog.getByLabel("API 配置").locator("option:checked")).toHaveText("未配置连接 · example-model");
  await dialog.getByRole("button", { name: "前往模型设置" }).click();
  await expect(page).toHaveURL(/#settings$/);
  await expect(dialog).toHaveCount(0);
  expect(writes).toEqual([]);
});
