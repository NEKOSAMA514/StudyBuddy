import { test, expect } from "@playwright/test";
import { noteGenerationBudgets } from "./support/settings";

const root = "/api/v1/settings/model/profiles";
test.beforeEach(async ({ request }) => {
  expect((await (await request.get("/__test__/identity")).json()).fake_services_used).toBe(true);
  await request.post(root + "/default/activate");
  const saved = await (await request.get(root)).json();
  for (const profile of saved.profiles) if (profile.id !== "default") await request.delete(root + "/" + profile.id);
});

test("服务商目录覆盖参考项目的全部对话入口，名称不附加括号说明", async ({ page }) => {
  // deepseek-harness ce7073d：catalogProviders 过滤掉仅提供分类器的 TypeSafe。
  const referenceIds = `amazon-bedrock ant-ling anthropic azure baseten cerebras cloudflare-ai-gateway
    cloudflare-workers-ai deepseek fireworks github-copilot google google-vertex groq huggingface kimi-coding
    meta minimax minimax-cn mistral moonshotai moonshotai-cn nvidia openai openai-codex opencode opencode-go
    openrouter qwen-token-plan qwen-token-plan-cn qwen-token-plan-individual radius together vercel-ai-gateway
    xai xiaomi xiaomi-token-plan-ams xiaomi-token-plan-cn xiaomi-token-plan-sgp zai zai-coding-cn`.split(/\s+/);
  await page.goto("/#settings");
  const options = page.getByLabel("服务商", { exact: true }).locator("option");
  const values = await options.evaluateAll(elements => elements.map(element => (element as HTMLOptionElement).value));
  expect(values.sort()).toEqual([...referenceIds, "modelscope", "siliconflow", "bailian", "zhipu", "custom"].sort());
  for (const name of await options.allTextContents()) expect(name).not.toMatch(/[（()）]/);
});

test("专属地址保存后仍识别服务商，共用地址的预设可按默认名称恢复", async ({ page }) => {
  await page.goto("/#settings");
  await page.getByRole("button", { name: "添加配置", exact: true }).click();
  const provider = page.getByLabel("服务商", { exact: true });
  await provider.selectOption("azure");
  await page.getByLabel("API 密钥", { exact: true }).fill("fake-resource-key");
  await expect(page.getByRole("button", { name: "读取可用模型", exact: true })).toBeDisabled();
  await page.getByLabel("API 地址", { exact: true }).fill("https://study-resource.openai.azure.com/openai/v1");
  await page.getByLabel("模型 ID", { exact: true }).fill("my-deployment");
  await page.getByRole("button", { name: "保存配置", exact: true }).click();
  await expect(page.locator(".notice[role='status']")).toContainText("配置已保存");
  await page.reload();
  await page.getByRole("button", { name: /Azure OpenAI/ }).click();
  await expect(provider).toHaveValue("azure");
  await expect(page.getByLabel("API 地址", { exact: true })).toHaveValue("https://study-resource.openai.azure.com/openai/v1");
  await provider.selectOption("qwen-token-plan-individual");
  await page.getByLabel("模型 ID", { exact: true }).fill("qwen-model");
  await page.getByRole("button", { name: "保存配置", exact: true }).click();
  await expect(page.locator(".notice[role='status']")).toContainText("配置已保存");
  await expect(provider).toHaveValue("qwen-token-plan-individual");
  await page.reload();
  await page.getByRole("button", { name: /Qwen Token Plan Individual/ }).click();
  await expect(provider).toHaveValue("qwen-token-plan-individual");
});

test("笔记风格统一保存生成预算，新增、启用和编辑 API 配置时预算保持不变", async ({ page, request }) => {
  const stylePath = "/api/v1/settings/note-style";
  const readStyle = async () => (await request.get(stylePath)).json();
  const previousStyle = await readStyle();
  const profiles = await (await request.get(root)).json();
  const outputs = [
    ["outline", "章节规划", 12000],
    ["extract", "信息提取", 13000],
    ["chapters", "正文生成（详尽／简洁）", 14000],
    ["overview", "整体概览", 6000],
    ["issue_quotes", "存疑引文修正", 15000],
    ["mind_map", "思维导图", 16000],
    ["connection_test", "连接测试", 512],
  ] as const;
  const budgets = {
    input_text_limit: 22000,
    video_body_input_text_limit: 14000,
    output_tokens: Object.fromEntries(outputs.map(([key, , value]) => [key, value])),
  };
  const noteStyleTab = page.getByRole("tab", { name: "笔记风格", exact: true });
  const apiTab = page.getByRole("tab", { name: "API设置", exact: true });
  const advancedGeneration = page.getByText("高级生成设置", { exact: true });
  const generation = page.locator("details").filter({ has: advancedGeneration });
  const outlineInput = generation.getByLabel("大纲规划预算（字符）", { exact: true });
  const bodyInput = generation.getByLabel("正文合批预算（字符）", { exact: true });
  const outputBudget = generation.getByRole("group", { name: "各阶段输出上限（Token）", exact: true });
  const outputInput = (label: string) => outputBudget.getByLabel(`${label}输出上限`, { exact: true });
  const saveStyle = page.getByRole("button", { name: "保存笔记风格", exact: true });
  const saveAPI = page.getByRole("button", { name: "保存配置", exact: true });
  const status = page.locator(".notice[role='status']");
  try {
    expect((await request.put(stylePath, { data: { note_style: "detailed", summary_prompt: "", ...noteGenerationBudgets } })).ok()).toBe(true);
    await page.goto("/#settings");
    await noteStyleTab.click();
    await expect(generation).toHaveJSProperty("open", false);
    await advancedGeneration.click();
    await expect(generation.getByRole("combobox")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "保存本组预算" })).toHaveCount(0);
    await expect(generation.getByRole("spinbutton").nth(2)).toHaveAccessibleName("章节规划输出上限");
    await expect(outputBudget.getByRole("spinbutton")).toHaveCount(outputs.length);
    for (const [key, label] of outputs) {
      await expect(outputInput(label)).toHaveValue(String(noteGenerationBudgets.output_tokens[key]));
    }
    const writes: unknown[] = [];
    page.on("request", write => {
      if (write.method() === "PUT" && write.url().endsWith(stylePath)) writes.push(write.postDataJSON());
    });
    for (const invalid of ["0", "1.5", ""]) {
      await outputInput("章节规划").fill(invalid);
      await saveStyle.click();
      expect(await outputInput("章节规划").evaluate((el: HTMLInputElement) => el.validity.valid)).toBe(false);
    }
    await outlineInput.fill(String(budgets.input_text_limit));
    await bodyInput.fill(String(budgets.video_body_input_text_limit));
    for (const [, label, value] of outputs) await outputInput(label).fill(String(value));
    await saveStyle.click();
    await expect.poll(readStyle).toMatchObject(budgets);
    expect(writes).toEqual([expect.objectContaining(budgets)]);
    expect(await (await request.get(root)).json()).toEqual(profiles);

    await apiTab.click();
    await page.getByText("高级设置", { exact: true }).click();
    await expect(page.getByRole("group", { name: "各阶段输出上限（Token）", exact: true })).toHaveCount(0);
    await page.getByRole("button", { name: "添加配置", exact: true }).click();
    await page.getByLabel("配置名称", { exact: true }).fill("预算关联测试");
    await page.getByLabel("服务商", { exact: true }).selectOption("custom");
    await page.getByLabel("API 地址", { exact: true }).fill("https://budget.invalid/v1");
    await page.getByLabel("模型 ID", { exact: true }).fill("budget-model");
    await saveAPI.click();
    await expect(status).toContainText("配置已保存");
    expect(await readStyle()).toMatchObject(budgets);
    await page.getByRole("button", { name: "启用此配置", exact: true }).click();
    await expect(status).toContainText("已启用");
    expect(await readStyle()).toMatchObject(budgets);
    await page.getByLabel("模型 ID", { exact: true }).fill("edited-budget-model");
    await saveAPI.click();
    await expect(status).toContainText("配置已保存");
    expect(await readStyle()).toMatchObject(budgets);

    await page.reload();
    await noteStyleTab.click();
    await advancedGeneration.click();
    await expect(outlineInput).toHaveValue(String(budgets.input_text_limit));
    await expect(bodyInput).toHaveValue(String(budgets.video_body_input_text_limit));
    for (const [, label, value] of outputs) await expect(outputInput(label)).toHaveValue(String(value));
    for (const [group, control] of [["input", outlineInput], ["output", outputBudget]] as const) {
      for (const width of [1280, 375]) {
        await page.setViewportSize({ width, height: 871 });
        for (const theme of ["light", "dark"]) {
          await page.locator("html").evaluate((el, value) => el.setAttribute("data-theme", value), theme);
          await control.scrollIntoViewIfNeeded();
          await page.screenshot({ path: test.info().outputPath(`budget-${group}-${theme}-${width}.png`), animations: "disabled" });
          const dialog = page.getByRole("dialog", { name: "设置", exact: true });
          expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
        }
      }
    }
    await page.getByRole("button", { name: "恢复大纲规划预算默认值" }).click();
    await page.getByRole("button", { name: "恢复正文合批预算默认值" }).click();
    await saveStyle.click();
    await expect.poll(readStyle).toMatchObject({ ...noteGenerationBudgets, output_tokens: budgets.output_tokens });
  } finally {
    await request.put(stylePath, { data: previousStyle });
    await request.post(`${root}/${profiles.active_id}/activate`);
  }
});

test("多组连接保存、启用、刷新、编辑、清空密钥和删除相互隔离", async ({ page, request }) => {
  await page.goto("/#settings");
  await expect(page.getByLabel("配置名称")).toHaveValue("魔搭");
  const previous = await (await request.get("/api/v1/settings/model")).json();
  await page.getByRole("button", { name: "添加配置", exact: true }).click();
  await page.getByLabel("配置名称").fill("测试网关");
  await page.getByLabel("服务商", { exact: true }).selectOption("custom");
  const address = page.getByLabel("API 地址", { exact: true });
  const key = page.getByLabel("API 密钥", { exact: true });
  await address.fill("https://gateway.invalid/v1");
  await expect(key).toHaveAccessibleDescription("这组连接还未保存密钥。");
  await key.fill("fake-browser-gateway");
  await page.getByLabel("模型 ID", { exact: true }).fill("gateway-model");
  await expect(page.getByRole("checkbox", { name: /我已了解/ })).toHaveCount(0);
  await page.getByRole("button", { name: "保存配置", exact: true }).click();
  await expect(page.locator(".notice[role='status']")).toContainText("配置已保存");
  expect((await (await request.get("/api/v1/settings/model")).json()).model).toBe(previous.model);
  await expect(key).toHaveValue("");
  expect(await (await request.get(root)).text()).not.toContain("fake-browser-gateway");
  expect(await page.evaluate(() => JSON.stringify(localStorage))).not.toContain("fake-browser-gateway");
  await page.getByRole("button", { name: "启用此配置", exact: true }).click();
  await expect(page.locator(".notice[role='status']")).toContainText("已启用");
  expect((await (await request.get("/api/v1/settings/model")).json()).model).toBe("gateway-model");
  await page.reload();
  await expect(page.getByLabel("配置名称")).toHaveValue("测试网关");
  await expect(key).toHaveValue("");
  const savedKeyHelp = "密钥已保存。留空保留，保存新值会替换。";
  await expect(key).toHaveAccessibleDescription(savedKeyHelp);
  await key.fill("fake-unsaved-replacement");
  await expect(key).toHaveAccessibleDescription(savedKeyHelp);
  await key.clear();
  await address.fill("https://another-gateway.invalid/v1");
  await expect(key).toHaveAccessibleDescription("API 地址已变更。请填写此地址对应的密钥。");
  await expect(page.getByRole("button", { name: "读取可用模型", exact: true })).toBeDisabled();
  await address.fill("https://gateway.invalid/v1/");
  await expect(key).toHaveAccessibleDescription(savedKeyHelp);
  await expect(page.getByRole("button", { name: "删除配置", exact: true })).toBeDisabled();
  await page.getByLabel("模型 ID", { exact: true }).fill("edited-model");
  await page.getByRole("button", { name: "保存配置", exact: true }).click();
  await expect(page.locator(".notice[role='status']")).toContainText("配置已保存");
  expect(await (await request.get("/api/v1/settings/model")).json()).toMatchObject({ model: "edited-model", has_token: true });
  await page.getByRole("button", { name: "删除已保存密钥", exact: true }).click();
  await expect(page.locator(".notice[role='status']")).toContainText("已删除这组配置的密钥");
  expect((await (await request.get("/api/v1/settings/model")).json()).has_token).toBe(false);
  await expect(key).toHaveAccessibleDescription("这组连接还未保存密钥。");
  await page.getByRole("button", { name: new RegExp("魔搭") }).click();
  await page.getByRole("button", { name: "启用此配置", exact: true }).click();
  await expect(page.locator(".notice[role='status']")).toContainText("已启用");
  await page.getByRole("button", { name: /测试网关/ }).click();
  await page.getByRole("button", { name: "删除配置", exact: true }).click();
  await expect(page.locator(".notice[role='status']")).toContainText("已删除配置");
  expect((await (await request.get(root)).json()).profiles).toHaveLength(1);
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog", { name: "设置", exact: true })).not.toBeVisible();
});

test("未保存的表单可读取模型和测试连接，切换配置后不残留密钥", async ({ page }) => {
  const calls: { path: string; body: any }[] = [];
  await page.route("**/settings/model/profiles/options*", route => {
    calls.push({ path: "options", body: route.request().postDataJSON() });
    return route.fulfill({ json: { models: ["discovered-model"] } });
  });
  await page.route("**/settings/model/profiles/test*", route => {
    calls.push({ path: "test", body: route.request().postDataJSON() });
    return route.fulfill({ json: { ok: true, elapsed_seconds: 0.1 } });
  });
  await page.goto("/#settings");
  await page.getByRole("button", { name: "添加配置", exact: true }).click();
  await page.getByLabel("服务商", { exact: true }).selectOption("custom");
  await page.getByLabel("API 地址", { exact: true }).fill("https://unsaved.invalid/v1");
  await page.getByLabel("API 密钥", { exact: true }).fill("fake-unsaved-browser");
  await page.getByRole("button", { name: "读取可用模型", exact: true }).click();
  await expect(page.locator(".notice[role='status']")).toContainText("已读取 1 个模型");
  await expect(page.getByRole("combobox", { name: "模型 ID", exact: true }).locator("option:not([disabled])"))
    .toHaveAttribute("value", "discovered-model");
  await page.getByLabel("配置名称").fill("未保存网关");
  await page.getByRole("combobox", { name: "模型 ID", exact: true }).selectOption("discovered-model");
  await expect(page.getByRole("checkbox", { name: /我已了解/ })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "测试连接", exact: true })).toBeEnabled();
  await page.getByRole("button", { name: "测试连接", exact: true }).click();
  await expect(page.getByRole("status").filter({ hasText: "连接成功" })).toBeVisible();
  expect(calls.map(c => c.path)).toEqual(["options", "test"]);
  for (const call of calls) {
    expect(call.body.base_url).toBe("https://unsaved.invalid/v1");
    expect(call.body.token).toBe("fake-unsaved-browser");
    expect(call.body).not.toHaveProperty("free_tier_confirmed");
  }
  await page.getByRole("button", { name: /魔搭/ }).click();
  await expect(page.getByLabel("API 密钥", { exact: true })).toHaveValue("");
  await expect(page.getByLabel("配置名称")).toHaveValue("魔搭");
  await expect(page.getByRole("button", { name: "手动输入", exact: true })).toHaveCount(0);
});

test("厂商预设无需填写地址，可读取模型、保存恢复且切换时隔离密钥", async ({ page, request }) => {
  const calls: { path: string; body: any }[] = [];
  for (const path of ["options", "test"]) {
    await page.route(`**/settings/model/profiles/${path}*`, route => {
      calls.push({ path, body: route.request().postDataJSON() });
      return route.fulfill({ json: path === "options" ? { models: ["provider-model"] } : { elapsed_seconds: 0.1 } });
    });
  }
  await page.goto("/#settings");
  const provider = page.getByLabel("服务商", { exact: true });
  await expect(provider).toHaveValue("modelscope");
  await expect(page.getByLabel("API 地址", { exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "添加配置", exact: true }).click();
  await provider.selectOption("deepseek");
  await expect(page.getByLabel("配置名称")).toHaveValue("DeepSeek");
  await page.getByLabel("API 密钥", { exact: true }).fill("fake-deepseek-browser");
  await page.getByRole("button", { name: "读取可用模型", exact: true }).click();
  await page.getByLabel("模型 ID", { exact: true }).selectOption("provider-model");
  await page.getByRole("button", { name: "测试连接", exact: true }).click();
  await expect(page.getByRole("status").filter({ hasText: "连接成功" })).toBeVisible();
  expect(calls.map(call => call.path)).toEqual(["options", "test"]);
  for (const call of calls) {
    expect(call.body.base_url).toBe("https://api.deepseek.com");
    expect(call.body.token).toBe("fake-deepseek-browser");
  }
  for (const width of [1280, 686, 375]) {
    await page.setViewportSize({ width, height: 871 });
    for (const theme of ["light", "dark"]) {
      await page.locator("html").evaluate((el, value) => el.setAttribute("data-theme", value), theme);
      const dialog = page.getByRole("dialog", { name: "设置", exact: true });
      expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
      await dialog.evaluate(el => { el.scrollTop = 0; });
      await page.screenshot({ path: test.info().outputPath(`provider-${theme}-${width}.png`), animations: "disabled" });
      await page.locator(".api-model-actions").scrollIntoViewIfNeeded();
      const manual = (await page.getByRole("button", { name: "手动输入", exact: true }).boundingBox())!;
      const read = (await page.getByRole("button", { name: "读取可用模型", exact: true }).boundingBox())!;
      expect(read.x - manual.x - manual.width >= 9 || read.y - manual.y - manual.height >= 9).toBe(true);
      await page.screenshot({ path: test.info().outputPath(`model-actions-${theme}-${width}.png`), animations: "disabled" });
    }
  }
  await page.getByRole("button", { name: "保存配置", exact: true }).click();
  await expect(page.locator(".notice[role='status']")).toContainText("配置已保存");
  const stored = (await (await request.get(root)).json()).profiles.at(-1);
  expect(stored.base_url).toBe("https://api.deepseek.com");
  expect(stored.model).toBe("provider-model");
  await page.getByRole("button", { name: "启用此配置", exact: true }).click();
  await expect(page.locator(".notice[role='status']")).toContainText("已启用");
  await page.reload();
  await expect(provider).toHaveValue("deepseek");
  await expect(page.getByLabel("API 地址", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "测试连接", exact: true })).toBeEnabled();
  await page.getByLabel("配置名称").fill("我的学习模型");
  await page.getByLabel("API 密钥", { exact: true }).fill("fake-unsaved-replacement");
  await provider.selectOption("siliconflow");
  await expect(page.getByLabel("配置名称")).toHaveValue("我的学习模型");
  await expect(page.getByLabel("API 密钥", { exact: true })).toHaveValue("");
  await expect(page.getByLabel("模型 ID", { exact: true })).toHaveValue("");
  await expect(page.getByRole("button", { name: "读取可用模型", exact: true })).toBeDisabled();
  await expect(page.getByRole("button", { name: "测试连接", exact: true })).toBeDisabled();
  await provider.selectOption("custom");
  await expect(page.getByLabel("API 地址", { exact: true })).toHaveValue("https://api.siliconflow.cn/v1");
});

test("已有模型 ID 不过滤读取的 36 个模型，选择与手填均可保存", async ({ page, request }) => {
  await page.goto("/#settings");
  const modelId = page.getByLabel("模型 ID", { exact: true });
  await expect(modelId).not.toHaveValue("");
  const models = [await modelId.inputValue(), ...Array.from({ length: 35 }, (_, i) => `Qwen/model-${i + 1}`)];
  await page.route("**/settings/model/profiles/options*", route => route.fulfill({ json: { models } }));
  await page.getByLabel("API 密钥", { exact: true }).fill("fake-model-picker");
  await page.getByRole("button", { name: "读取可用模型", exact: true }).click();
  await expect(page.locator(".notice[role='status']")).toContainText("已读取 36 个模型");
  const picker = page.getByRole("combobox", { name: "模型 ID", exact: true });
  await expect(modelId).toHaveCount(1);
  await expect(picker.locator("option:not([disabled])")).toHaveText(models);
  await picker.selectOption("Qwen/model-35");
  await expect(modelId).toHaveValue("Qwen/model-35");
  await page.getByRole("button", { name: "保存配置", exact: true }).click();
  await expect(page.locator(".notice[role='status']")).toContainText("配置已保存");
  expect((await (await request.get("/api/v1/settings/model")).json()).model).toBe("Qwen/model-35");
  await page.getByRole("button", { name: "读取可用模型", exact: true }).click();
  await expect(picker).toBeVisible();
  await page.getByRole("button", { name: "手动输入", exact: true }).click();
  await modelId.fill("manual/unlisted-model");
  await expect(picker).toHaveCount(0);
  await expect(modelId).toHaveCount(1);
  await page.getByRole("button", { name: "从列表选择", exact: true }).click();
  await expect(picker).toHaveValue("manual/unlisted-model");
  await expect(picker.locator("option:not([disabled])")).toHaveCount(37);
  await page.getByRole("button", { name: "手动输入", exact: true }).click();
  await page.getByRole("button", { name: "保存配置", exact: true }).click();
  await expect(page.locator(".notice[role='status']")).toContainText("配置已保存");
  await page.reload();
  await expect(modelId).toHaveValue("manual/unlisted-model");
  await request.put("/api/v1/settings/model", { data: { model: models[0], clear_token: true } });
});

test("窄屏明暗主题下配置选中清晰且与启用状态分离，表单无横向溢出", async ({ page, request }) => {
  const created = await request.post(root, { data: { name: "备用网关", base_url: "https://gateway.invalid/v1", model: "gateway-model", token: "fake-layout-key" } });
  expect(created.ok()).toBe(true);
  await page.goto("/#settings");
  const active = page.locator(".api-profile").filter({ hasText: "当前使用" });
  const alternate = page.getByRole("button", { name: /备用网关/ });
  for (const width of [375, 598, 1280]) {
    await page.setViewportSize({ width, height: 871 });
    for (const theme of ["light", "dark"]) {
      await page.locator("html").evaluate((el, value) => el.setAttribute("data-theme", value), theme);
      await active.focus();
      await active.press("Enter");
      await expect(active).toHaveAttribute("aria-pressed", "true");
      await expect(active.locator(".api-selected")).toBeVisible();
      await alternate.click();
      await expect(alternate).toHaveAttribute("aria-pressed", "true");
      await expect(alternate.locator(".api-selected")).toHaveText("✓ 正在编辑");
      await expect(active).toHaveAttribute("aria-pressed", "false");
      await expect(active.locator(".api-selected")).toHaveCount(0);
      await expect(page.getByLabel("配置名称")).toHaveValue("备用网关");
      const selectedStyle = await alternate.evaluate(el => ({ border: getComputedStyle(el).borderColor, background: getComputedStyle(el).backgroundColor }));
      const otherStyle = await active.evaluate(el => ({ border: getComputedStyle(el).borderColor, background: getComputedStyle(el).backgroundColor }));
      expect(selectedStyle.border).not.toBe(otherStyle.border);
      expect(selectedStyle.background).not.toBe(otherStyle.background);
      await page.getByText("高级设置", { exact: true }).click();
      await expect(page.getByLabel("并发请求数", { exact: true })).toBeVisible();
      const dialog = page.getByRole("dialog", { name: "设置", exact: true });
      expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
      await dialog.evaluate(el => { el.scrollTop = 0; });
      await page.screenshot({ path: test.info().outputPath(`api-${theme}-${width}.png`) });
      const help = dialog.locator("#api-key-help");
      await expect(help).toHaveCSS("font-size", "13px");
      if (width !== 598) {
        await help.scrollIntoViewIfNeeded();
        await page.screenshot({ path: test.info().outputPath(`api-key-help-${theme}-${width}.png`) });
      }
      await page.getByText("高级设置", { exact: true }).click();
    }
  }
  expect((await (await request.get(root)).json()).active_id).toBe("default");
});
