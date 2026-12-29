import { test, expect, type Page } from "@playwright/test";
import { taskResponse } from "./support/taskContract";
import { settingsRead } from "./support/settings";

async function workspace(page: Page, kind: "video" | "document") {
  const time = "2026-10-27T00:00:00Z";
  const task = { id: "tracked", video_id: "file", document_id: "file", status: "paused", stage: "checking", config: {}, timings: {}, warnings: [], error: null,
    created_at: time, updated_at: time, notes_state: "none", notes_revision: 0, request_count: 0,
    progress: { stage_labels: {}, segment: 0, total_segments: 1 } };
  const state = { task, latest: true, failures: 0, reads: 0, writes: [] as string[], bodies: [] as any[], failWrite: false, dropWrite: false, missing: false, failList: false,
    listStatus: "", pinned: false, listGate: undefined as Promise<void> | undefined, traffic: [] as string[],
    extraction: null as any, listDelay: 0, active: 0, maxActive: 0, lists: 0, fileId: "file" };
  const value = () => kind === "video" ? taskResponse(state.task) : state.task;
  const file = () => ({ id: state.fileId, kind, filename: "恢复测试", pinned: state.pinned, duration: 120, size_bytes: 10, created_at: time,
    format: "txt", unit_count: 1, character_count: 10, extracted: true, warnings: [], latest_task: state.latest ? { ...value(), status: state.listStatus || state.task.status } : null, extraction: state.extraction });
  await page.route("**/api/v1/**", async route => {
    const path = new URL(route.request().url()).pathname.replace("/api/v1", "");
    state.traffic.push(route.request().method() + " " + path);
    if (await settingsRead(route)) return;
    if (route.request().method() === "POST" && /\/(stop|resume|retry)$|\/analyses$/.test(path)) {
      state.writes.push(path);
      state.bodies.push(route.request().postDataJSON());
      if (state.failWrite) return route.fulfill({ status: 400, json: { error: { message: "提交失败，状态未变", error_id: "write" } } });
      if (state.dropWrite) return route.abort("connectionreset");
      state.task.status = path.endsWith("stop") ? "paused" : "running";
      return route.fulfill({ json: { task_id: state.task.id, status: state.task.status } });
    }
    if (path === "/videos" || path === "/documents") {
      if (state.failList) return route.fulfill({ status: 503, json: { error: { message: "列表暂不可用", error_id: "list" } } });
      if (path === (kind === "video" ? "/videos" : "/documents")) {
        state.lists++; state.active++; state.maxActive = Math.max(state.maxActive, state.active);
        if (state.listDelay) await new Promise(resolve => setTimeout(resolve, state.listDelay));
        const json = [file()];
        if (state.listGate) await state.listGate;
        state.active--;
        return route.fulfill({ json });
      }
      return route.fulfill({ json: [] });
    }
    if (path === (kind === "video" ? "/tasks/tracked" : "/document-tasks/tracked")) {
      state.reads++;
      if (state.missing) return route.fulfill({ status: 404, json: { error: { message: "任务不存在", error_id: "missing" } } });
      if (state.failures-- > 0) return route.fulfill({ status: 503, json: { error: { message: "暂时断开", error_id: "read" } } });
      return route.fulfill({ json: value() });
    }
    if (path.endsWith("/extraction")) return route.fulfill({ json: state.extraction });
    if (path.endsWith("/analysis-preview")) return route.fulfill({ json: { eligible: true, character_count: 10, estimated_segments: 1,
      reason: null, limits: { characters: 100000 } } });
    if (path.endsWith("/analyses") || path.endsWith("/evidence")) return route.fulfill({ json: [] });
    if (path.endsWith("/content")) return route.fulfill({ json: { units: [], total: 0, offset: 0 } });
    if (path.endsWith("/playback")) return route.fulfill({ json: { status: "failed", direct: false, original_url: "/empty.mp4", url: null, mime_type: "video/mp4", error: null } });
    if (path === "/health") return route.fulfill({ json: { model_configured: true, supported_video_extensions: ["mp4"], max_upload_bytes: 1000000 } });
    if (path === "/diagnostics/client-errors") return route.fulfill({ json: { error_id: "test", log_saved: true } });
    throw new Error(`Unexpected ${route.request().method()} ${path}`);
  });
  return state;
}

for (const kind of ["video", "document"] as const) {
  test(`${kind} 回执已接受后读取失败仍同步且不重复提交`, async ({ page }) => {
    const state = await workspace(page, kind);
    await page.clock.install();
    await page.goto("/#summary/file");
    state.failures = 2;
    await expect(page.locator("#" + kind + "-notes.reader-paper .task-panel .status-pill")).toHaveText("已停止");
    await expect(page.locator(".reader-cover")).toBeVisible();
    const steps = page.locator(".workflow-steps li:visible");
    await expect(steps).toHaveCount(1);
    await page.getByRole("button", { name: "展开详情", exact: true }).click();
    await expect(steps).toHaveCount(kind === "video" ? 6 : 5);
    await expect(page.getByRole("region", { name: "任务动态", exact: true })).toBeVisible();
    await page.getByRole("button", { name: "收起详情", exact: true }).click();
    await expect(page.getByRole("button", { name: "阅读设置" })).toBeVisible();
    await page.getByRole("button", { name: "继续处理", exact: true }).click();
    await expect(page.getByText("操作已接受，正在同步状态", { exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "继续处理", exact: true })).toHaveCount(0);
    await page.clock.runFor(5100);
    await expect.poll(() => state.reads).toBe(2);
    await page.clock.runFor(5100);
    await expect(page.getByText("操作已接受，正在同步状态", { exact: true })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "停止处理", exact: true })).toBeEnabled();
    expect(state.writes).toHaveLength(1);
  });
}

test("提取完成使用回执接管任务，列表尚无 latest_task", async ({ page }) => {
  const state = await workspace(page, "document");
  state.latest = false;
  state.task.status = "running";
  state.extraction = { source_id: "file", document_id: "file", task_id: "tracked", status: "running", parser: "local", progress: {}, error: null };
  await page.clock.install();
  await page.goto("/#summary/file");
  await expect(page.getByRole("heading", { name: "恢复测试", exact: true })).toBeVisible();
  state.extraction.status = "done";
  await page.clock.runFor(2100);
  await expect(page.getByRole("button", { name: "停止处理", exact: true })).toBeEnabled();
  expect(state.reads).toBeGreaterThan(0);
  expect(state.writes).toEqual([]);
});

test("首次列表失败结束加载，详情也能手动重新读取", async ({ page }) => {
  const state = await workspace(page, "document");
  state.failList = true;
  await page.goto("/#summary/file");
  await expect(page.getByText("文件列表读取失败，请重新读取。", { exact: true })).toBeVisible();
  await expect(page.getByText("文件不存在或已被删除。", { exact: true })).toHaveCount(0);
  state.failList = false;
  await page.getByRole("button", { name: "重新读取", exact: true }).click();
  await expect(page.getByRole("heading", { name: "恢复测试", exact: true })).toBeVisible();
});

test("慢后台刷新串行读取并能持续更新", async ({ page }) => {
  const state = await workspace(page, "video");
  state.task.status = "running";
  await page.goto("/#summary");
  await expect(page.locator(".file-list .file-name")).toHaveText(["恢复测试"]);
  state.listDelay = 2600;
  await expect.poll(() => state.lists, { timeout: 15000 }).toBeGreaterThanOrEqual(3);
  expect(state.maxActive).toBe(1);
  state.task.status = "paused";
  await expect(page.locator(".file-list .status-pill")).toHaveText(["已停止"]);
  state.listDelay = 0;
  await page.goto("/#home");
  await page.unrouteAll({ behavior: "wait" });
});

for (const kind of ["video", "document"] as const) for (const action of ["start", "stop", "resume", "retry"] as const) {
  for (const scenario of ["single", "continuous", "rejected", "leave"] as const) {
    test(`${kind}/${action}/${scenario} 写回执与状态读取分离`, async ({ page }) => {
      const state = await workspace(page, kind);
      state.latest = action !== "start";
      const originalStatus = action === "stop" ? "running" : action === "retry" ? "failed" : "paused";
      state.task.status = originalStatus;
      await page.clock.install({ time: new Date("2026-10-27T00:00:00Z") });
      await page.clock.pauseAt(new Date("2026-10-27T00:00:01Z"));
      await page.goto("/#summary/file");
      await expect(page.getByRole("heading", { name: "恢复测试", exact: true })).toBeVisible();
      state.failWrite = scenario === "rejected";
      state.failures = scenario === "continuous" ? 2 : scenario === "rejected" ? 0 : 1;
      if (action === "start") {
        await page.getByRole("button", { name: kind === "video" ? "开始处理" : "生成笔记", exact: true }).click();
        const dialog = page.getByRole("dialog", { name: "生成笔记", exact: true });
        await dialog.getByRole("button", { name: "生成笔记", exact: true }).click();
        if (scenario === "rejected") {
          await expect(dialog).toBeVisible();
          await expect(page.getByRole("alert").filter({ hasText: "提交失败，状态未变" })).toBeVisible();
          await dialog.getByRole("button", { name: "取消", exact: true }).click();
        } else await expect(dialog).toHaveCount(0);
        expect(state.bodies).toEqual([kind === "video" ? { asr_option: "paraformer", ocr_option: "rapidocr", llm_profile_id: "default", note_style: "detailed" }
          : { llm_profile_id: "default", note_style: "detailed" }]);
      } else await page.getByRole("button", { name: action === "stop" ? "停止处理" : action === "resume" ? "继续处理" : kind === "video" ? "复用已有识别，重试任务" : "重试任务", exact: true }).click();
      if (scenario === "rejected") {
        if (action !== "start") await expect(page.getByRole("alert").filter({ hasText: "提交失败，状态未变" })).toBeVisible();
        await expect(page.getByText("操作已接受，正在同步状态", { exact: true })).toHaveCount(0);
        expect(state.task.status).toBe(originalStatus);
        await expect(page.getByRole("button", { name: action === "start" ? kind === "video" ? "开始处理" : "生成笔记" : action === "stop" ? "停止处理" : action === "resume" ? "继续处理" : kind === "video" ? "复用已有识别，重试任务" : "重试任务", exact: true })).toBeEnabled();
        const before = state.reads;
        await page.clock.runFor(500);
        await expect.poll(() => state.reads).toBe(action === "stop" ? before + 1 : before);
      } else {
        await expect(page.getByText("操作已接受，正在同步状态", { exact: true })).toBeVisible();
        await expect(page.locator("#" + kind + "-notes.reader-paper .task-panel")).toBeVisible();
        await expect(page.locator(".reader-toolbar .format-button")).toBeVisible();
        await expect(page.locator(".empty-summary, .player-panel:not(.floating-player), .document-heading")).toHaveCount(0);
        await expect.poll(() => state.reads).toBe(1);
        if (scenario === "leave") {
          state.latest = true; // 列表已追上，离页后不再启动详情精确轮询。
          await page.locator(".detail-back").focus();
          await page.keyboard.press("Enter");
          await expect(page.getByRole("region", { name: "文件列表", exact: true })).toBeVisible();
          await page.clock.runFor(11000);
          expect(state.reads).toBe(1);
        } else {
          await page.clock.runFor(5000);
          await expect.poll(() => state.reads).toBe(2);
          if (scenario === "continuous") {
            await expect(page.getByText("操作已接受，正在同步状态", { exact: true })).toBeVisible();
            await page.clock.runFor(5000);
            await expect.poll(() => state.reads).toBe(3);
          }
          await expect(page.getByText("操作已接受，正在同步状态", { exact: true })).toHaveCount(0);
          await expect(page.locator("#" + kind + "-notes.reader-paper .task-panel")).toBeVisible();
          await expect(page.getByRole("button", { name: action === "stop" ? "继续处理" : "停止处理", exact: true })).toBeEnabled();
        }
      }
      expect(state.writes).toHaveLength(1);
    });
  }
}

for (const kind of ["video", "document"] as const) {
  test(`${kind} 确定任务不存在停止重连，手动刷新只读取`, async ({ page }) => {
    const state = await workspace(page, kind);
    state.missing = true;
    await page.clock.install();
    await page.goto("/#summary/file");
    await page.getByRole("button", { name: "继续处理", exact: true }).click();
    await expect(page.getByRole("button", { name: "重新读取任务", exact: true })).toBeVisible();
    await page.clock.runFor(15000);
    expect(state.reads).toBe(1);
    state.missing = false;
    await page.getByRole("button", { name: "重新读取任务", exact: true }).click();
    await expect(page.getByRole("button", { name: "停止处理", exact: true })).toBeEnabled();
    expect(state.writes).toHaveLength(1);
  });

  test(`${kind} 操作前旧读取迟到不能覆盖确认后的状态`, async ({ page }) => {
    const state = await workspace(page, kind);
    state.task.status = "running";
    let release!: () => void, arrived!: () => void;
    const held = new Promise<void>(resolve => { release = resolve; });
    const started = new Promise<void>(resolve => { arrived = resolve; });
    let finish!: () => void;
    const completed = new Promise<void>(resolve => { finish = resolve; });
    let calls = 0;
    await page.route(`**/api/v1/${kind === "video" ? "tasks" : "document-tasks"}/tracked`, async route => {
      if (++calls !== 1) return route.fallback();
      const old = kind === "video" ? taskResponse({ ...state.task }) : { ...state.task };
      arrived(); await held;
      await route.fulfill({ json: old }).catch(() => {});
      finish();
    });
    await page.clock.install();
    await page.goto("/#summary/file");
    await page.clock.runFor(600); await started;
    await page.getByRole("button", { name: "停止处理", exact: true }).click();
    await expect(page.getByRole("button", { name: "继续处理", exact: true })).toBeEnabled();
    release();
    await completed;
    await expect(page.getByRole("button", { name: "继续处理", exact: true })).toBeEnabled();
    expect(state.writes).toHaveLength(1);
  });
}

for (const initial of ["running", "done"] as const) {
  test(`文档 ${initial} 提取记录仅接管一次且刷新不提交任务`, async ({ page }) => {
    const state = await workspace(page, "document");
    state.latest = false;
    state.task.status = "paused";
    state.extraction = { source_id: "source", document_id: "file", task_id: "tracked", status: initial, parser: "local", progress: {}, error: null };
    await page.clock.install();
    await page.goto("/#summary/file");
    await expect(page.getByRole("heading", { name: "恢复测试", exact: true })).toBeVisible();
    if (initial === "running") {
      await page.getByRole("button", { name: "原文", exact: true }).click();
      await expect(page.getByRole("region", { name: "文档内容预览", exact: true })).toBeVisible();
      await page.getByRole("button", { name: "关闭资料面板", exact: true }).click();
      expect(state.reads).toBe(0);
      state.extraction.status = "done";
      await page.clock.runFor(1600);
    }
    await expect(page.getByRole("button", { name: "继续处理", exact: true })).toBeEnabled();
    await page.clock.runFor(5000);
    expect(state.reads).toBe(1);
    await page.reload();
    await expect(page.getByRole("button", { name: "继续处理", exact: true })).toBeEnabled();
    expect(state.reads).toBe(2);
    expect(state.writes).toEqual([]);
  });
}

test("历史 done 提取记录不覆盖最新手动任务", async ({ page }) => {
  const state = await workspace(page, "document");
  state.extraction = { source_id: "old-source", document_id: "file", task_id: "old-task", status: "done", parser: "local", progress: {}, error: null };
  await page.clock.install();
  await page.goto("/#summary/file");
  await expect(page.getByRole("button", { name: "继续处理", exact: true })).toBeEnabled();
  await page.getByRole("button", { name: "继续处理", exact: true }).click();
  await expect(page.getByRole("button", { name: "停止处理", exact: true })).toBeEnabled();
  await page.clock.runFor(6000);
  expect(state.writes).toEqual(["/document-tasks/tracked/resume"]);
  await expect(page.getByRole("button", { name: "停止处理", exact: true })).toBeEnabled();
});

test("首次任一列表接口失败可恢复，已有列表失败保留文件", async ({ page }) => {
  const state = await workspace(page, "video");
  let failed = true;
  await page.route("**/api/v1/documents", route => failed
    ? route.fulfill({ status: 503, json: { error: { error_id: "documents", message: "文档列表读取失败" } } }) : route.fallback());
  await page.goto("/#summary");
  const list = page.getByRole("region", { name: "文件列表", exact: true });
  await expect(list.getByRole("button", { name: "重新读取", exact: true })).toBeEnabled();
  await expect(list).not.toContainText("正在读取文件…");
  failed = false;
  await list.getByRole("button", { name: "重新读取", exact: true }).click();
  await expect(list.locator(".file-name")).toHaveText(["恢复测试"]);
  state.task.status = "running";
  await page.reload();
  await expect(list.locator(".file-name")).toHaveText(["恢复测试"]);
  failed = true;
  await expect(list.getByRole("button", { name: "重新读取", exact: true })).toBeEnabled();
  await expect(list.locator(".file-name")).toHaveText(["恢复测试"]);
  failed = false;
  await list.getByRole("button", { name: "重新读取", exact: true }).click();
  await expect(list.getByRole("button", { name: "重新读取", exact: true })).toHaveCount(0);
});

test("新提取去重到已有文档时接管新任务而非列表旧任务", async ({ page }) => {
  const state = await workspace(page, "document");
  state.extraction = { source_id: "file", document_id: null, task_id: "tracked", status: "running", parser: "local", progress: {}, error: null };
  await page.clock.install();
  await page.goto("/#summary/file");
  await expect(page.getByRole("region", { name: "文档提取进度", exact: true })).toBeVisible();
  state.fileId = "existing";
  state.extraction = { ...state.extraction, document_id: "existing", status: "done" };
  state.task.document_id = "existing";
  state.task.status = "running";
  // A stale existing task is returned by the list, while the extraction receipt identifies the new one.
  await page.route("**/api/v1/documents", route => route.fulfill({ json: [{ id: "existing", kind: "document", filename: "已有文档", format: "txt", extracted: true,
    size_bytes: 10, unit_count: 1, character_count: 10, created_at: state.task.created_at, warnings: [], extraction: state.extraction,
    latest_task: { ...state.task, id: "old-task", status: "paused" } }] }));
  await page.clock.runFor(1600);
  await expect(page).toHaveURL(/#summary\/existing$/);
  await expect(page.getByRole("button", { name: "停止处理", exact: true })).toBeEnabled();
  expect(state.reads).toBeGreaterThan(0);
  expect(state.writes).toEqual([]);
});

test("删除后的手动刷新等待旧后台读取，但另发操作后的读取", async ({ page }) => {
  const state = await workspace(page, "video");
  state.task.status = "running";
  await page.clock.install();
  await page.goto("/#summary");
  const list = page.getByRole("region", { name: "文件列表", exact: true });
  await expect(list.locator(".file-name")).toHaveText(["恢复测试"]);
  let release!: () => void, arrived!: () => void, removed = false, reads = 0;
  const held = new Promise<void>(resolve => { release = resolve; });
  const started = new Promise<void>(resolve => { arrived = resolve; });
  await page.route("**/api/v1/videos", async route => {
    reads++;
    if (reads === 1) {
      const json = [{ id: "file", filename: "恢复测试", duration: 120, size_bytes: 10, created_at: state.task.created_at, latest_task: taskResponse(state.task) }];
      arrived(); await held;
      return route.fulfill({ json });
    }
    return removed ? route.fulfill({ json: [] }) : route.fallback();
  });
  await page.route("**/api/v1/videos/file", route => {
    expect(route.request().method()).toBe("DELETE"); removed = true;
    return route.fulfill({ json: {} });
  });
  await page.clock.runFor(2000); await started;
  await list.getByRole("button", { name: "管理文件：恢复测试", exact: true }).click();
  await page.getByRole("button", { name: "删除", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "删除文件？", exact: true });
  await dialog.getByRole("button", { name: "确认删除", exact: true }).click();
  await expect.poll(() => removed).toBe(true);
  await expect(dialog).toBeVisible();
  expect(reads).toBe(1);
  release();
  await expect(dialog).toHaveCount(0);
  await expect(list.locator(".file-name")).toHaveCount(0);
  expect(reads).toBe(2);
});

for (const backgroundKind of ["video", "document"] as const) {
  test(`${backgroundKind} 后台刷新与文档交接同时遇到三秒列表响应仍更新终态`, async ({ page }) => {
    const state = await workspace(page, "document");
    state.latest = false;
    state.extraction = { source_id: "file", document_id: "file", task_id: "tracked", status: "running", parser: "local", progress: {}, error: null };
    const background = { id: "background", kind: backgroundKind, filename: "后台资料", duration: 120, format: "txt", extracted: true,
      unit_count: 1, character_count: 10, size_bytes: 10, created_at: state.task.created_at,
      latest_task: { ...state.task, id: "background-task", video_id: "background", document_id: "background", status: "running" } };
    const reads = { videos: 0, documents: 0, completed: 0, active: 0, maxActive: 0, extraction: 0 };
    await page.route("**/api/v1/documents/file/extraction", route => {
      reads.extraction++;
      return route.fulfill({ json: state.extraction });
    });
    for (const path of ["videos", "documents"] as const) {
      await page.route(`**/api/v1/${path}`, async route => {
        const count = ++reads[path];
        const current = { ...background, latest_task: backgroundKind === "video" ? taskResponse(background.latest_task) : { ...background.latest_task } };
        const json = path === "videos" ? backgroundKind === "video" ? [current] : [] : [
          { id: "file", kind: "document", filename: "恢复测试", format: "txt", extracted: true, size_bytes: 10,
            unit_count: 1, character_count: 10, created_at: state.task.created_at, extraction: state.extraction, latest_task: null },
          ...(backgroundKind === "document" ? [current] : []),
        ];
        if (path === "videos") { reads.active++; reads.maxActive = Math.max(reads.maxActive, reads.active); }
        try {
          if (count > 1) await new Promise(resolve => setTimeout(resolve, 3000));
          await route.fulfill({ json });
          if (path === "videos") reads.completed++;
        } finally { if (path === "videos") reads.active--; }
      });
    }
    try {
      await page.goto("/#summary/file");
      const row = page.locator(".sidebar .library-item").filter({ hasText: "后台资料" });
      await expect(row).toContainText("处理中");
      await expect.poll(() => [reads.videos, reads.documents]).toEqual([2, 2]);
      background.latest_task.status = "succeeded";
      await expect(row).toContainText("笔记已生成", { timeout: 16000 });
      expect(reads.extraction).toBeGreaterThanOrEqual(2);
      expect(reads.completed).toBeGreaterThanOrEqual(3);
      expect(reads.maxActive).toBe(1);
      expect(state.writes).toEqual([]);
    } finally {
      await test.info().attach("refresh-history", { body: JSON.stringify(reads), contentType: "application/json" });
      await page.goto("/#home");
      await page.unrouteAll({ behavior: "wait" });
    }
  });
}

test("资料删除回执先关框退出详情，旧列表与读取失败不覆盖清理警告", async ({ page }) => {
  const state = await workspace(page, "document");
  await page.setViewportSize({ width: 1280, height: 871 });
  const item = { id: "file", kind: "document", filename: "回执样本.txt", format: "txt", extracted: false,
    created_at: "2026-10-27", size_bytes: 4, unit_count: 0, character_count: 0, latest_task: null };
  const other = { ...item, id: "other", filename: "后台资料.txt", latest_task: { ...state.task, document_id: "other", status: "running" } };
  let deleted = false, reads = 0, writes = 0, fail = true, release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/api/v1/documents", async route => {
    const snapshot = deleted ? [other] : [item, other];
    if (++reads === 2) await held;
    else if (deleted && fail) return route.fulfill({ status: 503, json: { error: { error_id: "list", message: "读失败" } } });
    await route.fulfill({ json: snapshot });
  });
  await page.route("**/api/v1/documents/file", route => {
    expect(route.request().method()).toBe("DELETE"); writes++; deleted = true;
    return route.fulfill({ json: { deleted: true, warning: { error_id: "cleanup-111", message: "文档记录已删除，部分本地文件未能清理。" } } });
  });
  await page.goto("/#summary/file");
  await expect(page.getByRole("heading", { name: item.filename, exact: true })).toBeVisible();
  await expect.poll(() => reads).toBe(2);
  await page.locator(".sidebar").getByRole("button", { name: "管理文件：" + item.filename }).click();
  await page.getByRole("button", { name: "删除", exact: true }).click();
  await page.getByRole("button", { name: "确认删除", exact: true }).click();
  try {
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await expect(page).toHaveURL(/#summary$/);
    await expect(page.locator(".file-list .file-name")).toHaveText([other.filename]);
    await expect(page.locator(".file-list .file-name")).toBeEnabled();
    await expect(page.getByRole("alert").filter({ hasText: "cleanup-111" })).toBeVisible();
  } finally { release(); }
  const retry = page.getByRole("button", { name: "重新读取", exact: true });
  await expect(retry).toBeEnabled();
  await expect(page.locator(".file-list .file-name")).toHaveText([other.filename]);
  await expect(page.getByRole("alert").filter({ hasText: "cleanup-111" })).toBeVisible();
  const methods: string[] = [];
  page.on("request", request => { if (request.url().includes("/api/v1/")) methods.push(request.method()); });
  fail = false; await retry.click();
  await expect(retry).toHaveCount(0);
  await expect(page.locator(".file-list .file-name")).toHaveText([other.filename]);
  expect(writes).toBe(1); expect(methods.length).toBeGreaterThan(0); expect(new Set(methods)).toEqual(new Set(["GET"]));
});

test("文档上传与改名置顶按写回执更新，列表读取失败不撤销", async ({ page }) => {
  await workspace(page, "document");
  let doc = { id: "receipt", kind: "document", filename: "资料回执.txt", format: "txt", extracted: false, pinned: false,
    created_at: "2026-10-27", size_bytes: 4, unit_count: 0, character_count: 0, latest_task: null };
  let uploaded = false;
  const writes: string[] = [];
  await page.route("**/api/v1/health", route => route.fulfill({ json: {
    model_configured: false, supported_document_extensions: ["txt"], supported_video_extensions: [], max_upload_bytes: 100000 } }));
  await page.route("**/api/v1/documents", route => {
    if (route.request().method() === "POST") {
      writes.push("POST"); const reused = uploaded; uploaded = true;
      return route.fulfill({ status: 201, json: { ...doc, reused } });
    }
    return uploaded ? route.fulfill({ status: 503, json: { error: { message: "列表暂不可用", error_id: "list" } } })
      : route.fulfill({ json: [] });
  });
  await page.route("**/api/v1/documents/receipt", route => {
    expect(route.request().method()).toBe("PATCH");
    writes.push("PATCH"); doc = { ...doc, ...route.request().postDataJSON() };
    return route.fulfill({ json: doc });
  });
  await page.goto("/#home");
  for (let n = 0; n < 2; n++) {
    await page.getByLabel("选择本地文件").setInputFiles({ name: doc.filename, mimeType: "text/plain", buffer: Buffer.from("test") });
    await expect(page.locator(".document-heading")).toContainText("原文件已保存，待开始处理");
    await expect(page.getByRole("button", { name: "重新读取", exact: true })).toBeEnabled();
    await page.locator(".detail-back").click();
  }
  await page.evaluate(() => { location.hash = "#summary"; });
  const list = page.locator(".file-list");
  await expect(list.locator(".file-name")).toHaveText([doc.filename]);
  await list.getByRole("button", { name: "管理文件：" + doc.filename }).click();
  await page.getByRole("button", { name: "重命名", exact: true }).click();
  await page.getByLabel("文件名称").fill("新名称");
  await page.getByRole("button", { name: "保存名称", exact: true }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(list.locator(".file-name")).toHaveText(["新名称"]);
  await list.getByRole("button", { name: "管理文件：新名称" }).click();
  await page.getByRole("button", { name: "置顶", exact: true }).click();
  await expect(list.locator(".file-pin")).toHaveText("置顶");
  await expect(list.locator(".status-pill")).toHaveText("待处理");
  expect(writes).toEqual(["POST", "POST", "PATCH", "PATCH"]);
});

test("改名被拒时保留输入，丢回执时先查资料且不重发", async ({ page }) => {
  await workspace(page, "document");
  const doc = { kind: "document", id: "file", filename: "原名", format: "txt", extracted: false,
    created_at: "2026-10-27", unit_count: 0, character_count: 0, latest_task: null, size_bytes: 4 };
  let writes = 0, reads = 0;
  await page.route("**/api/v1/documents", route => { reads++; return route.fulfill({ json: [doc] }); });
  await page.route("**/api/v1/documents/file", route => {
    if (++writes === 1) return route.fulfill({ status: 409, json: { error: { message: "暂不能改名", error_id: "denied" } } });
    doc.filename = route.request().postDataJSON().filename;
    return route.abort("connectionreset");
  });
  await page.goto("/#summary");
  await page.locator(".file-list").getByRole("button", { name: "管理文件：原名" }).click();
  await page.getByRole("button", { name: "重命名", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("文件名称").fill("新名");
  await dialog.getByRole("button", { name: "保存名称" }).click();
  await expect(dialog.getByLabel("文件名称")).toHaveValue("新名");
  await expect(page.getByRole("alert").filter({ hasText: "暂不能改名" })).toBeVisible();
  expect(writes).toBe(1); expect(reads).toBe(1);
  await dialog.getByRole("button", { name: "保存名称" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.locator(".file-list .file-name")).toHaveText("新名");
  expect(writes).toBe(2); expect(reads).toBe(2);
});

// 记录实际经过浏览器路由的业务请求；诊断上报不属于重新提交。
async function receiptHistory(state: Awaited<ReturnType<typeof workspace>>, result: string) {
  await test.info().attach("receipt-history", { body: JSON.stringify({ result, requests: state.traffic,
    writes: state.writes, exactReads: state.reads }, null, 2), contentType: "application/json" });
}

for (const kind of ["video", "document"] as const) {
  test(`${kind} 跨页找回首读失败的原编号，空列表摘要不丢进度`, async ({ page }) => {
    const state = await workspace(page, kind);
    state.latest = false; state.failures = 1;
    await page.clock.install({ time: new Date("2026-10-27T00:00:00Z") });
    await page.clock.pauseAt(new Date("2026-10-27T00:00:01Z"));
    await page.goto("/#summary/file");
    await page.getByRole("button", { name: kind === "video" ? "开始处理" : "生成笔记", exact: true }).click();
    await page.getByRole("dialog").getByRole("button", { name: "生成笔记", exact: true }).click();
    await expect(page.getByText("操作已接受，正在同步状态", { exact: true })).toBeVisible();
    await expect.poll(() => state.reads).toBe(1);
    await page.locator(".detail-back").focus(); await page.keyboard.press("Enter");
    const row = page.locator(".file-list");
    await expect(row.locator(".file-name")).toBeVisible();
    await page.clock.runFor(2100);
    await expect(row.locator(".status-pill")).toHaveText("处理中");
    expect(state.reads).toBe(2);
    await row.locator(".file-name").click();
    await expect(page.getByRole("button", { name: "停止处理", exact: true })).toBeEnabled();
    // 再次离页时列表仍为空；已展示的精确进度不能丢失，后台能结束在原任务终态。
    await page.locator(".detail-back").focus(); await page.keyboard.press("Enter");
    await expect(row.locator(".file-name")).toBeVisible();
    state.task.status = "paused";
    await page.clock.runFor(2100);
    await expect(row.locator(".status-pill")).toHaveText("已停止");
    expect(state.reads).toBe(4);
    expect(state.writes).toEqual([kind === "video" ? "/videos/file/analyses" : "/documents/file/analyses"]);
    await receiptHistory(state, "首个精确 GET 503；列表 latest_task 为空；离页后显示处理中；返回详情可停止原任务，再离页后原任务已停止");
  });
}

for (const [kind, pinBeforeRelease] of [["document", true], ["document", false], ["video", true]] as const) {
  test(`${kind === "video" ? "视频" : "文档"}回执：${pinBeforeRelease ? "旧列表挂起时" : "旧列表应用后"}置顶，新刷新失败仍自动跟踪`, async ({ page }) => {
    const state = await workspace(page, kind);
    const files = kind === "video" ? "videos" : "documents";
    state.latest = false; state.failures = 1;
    await page.clock.install({ time: new Date("2026-10-27T00:00:00Z") });
    await page.clock.pauseAt(new Date("2026-10-27T00:00:01Z"));
    await page.goto("/#summary/file");
    const firstFailure = page.waitForResponse(r => r.url().endsWith(kind === "video" ? "/tasks/tracked" : "/document-tasks/tracked") && r.status() === 503);
    await page.getByRole("button", { name: kind === "video" ? "开始处理" : "生成笔记", exact: true }).click();
    await page.getByRole("dialog").getByRole("button", { name: "生成笔记", exact: true }).click();
    await firstFailure;
    await page.locator(".detail-back").focus(); await page.keyboard.press("Enter");
    const list = page.locator(".file-list"), pill = list.locator(".status-pill");
    await expect(pill).toHaveText(kind === "video" ? "未生成笔记" : "已提取");

    state.latest = true; // 旧读取已取得 running 快照，但尚未返回给页面。
    let release!: () => void, pins = 0;
    state.listGate = new Promise<void>(resolve => { release = resolve; });
    await page.route(`**/api/v1/${files}/file`, route => {
      expect(route.request().method()).toBe("PATCH");
      expect(route.request().postDataJSON()).toEqual({ pinned: true });
      pins++; state.pinned = true;
      return route.fulfill({ json: { id: "file", pinned: true } });
    });
    try {
      await page.clock.runFor(2100);
      await expect.poll(() => state.active).toBe(1);
      if (!pinBeforeRelease) { release(); await expect(pill).toHaveText("处理中"); }
      await page.route(`**/api/v1/${files}`, route => route.fulfill({
        status: 503, json: { error: { message: "列表暂不可用", error_id: "list" } },
      }), { times: 1 });
      await list.getByRole("button", { name: "管理文件：恢复测试" }).click();
      await page.getByRole("button", { name: "置顶", exact: true }).click();
      await expect(list.locator(".file-pin")).toHaveText("置顶");
    } finally { release(); }
    await expect(page.getByRole("button", { name: "重新读取", exact: true })).toBeEnabled();

    state.task.status = "succeeded";
    await page.clock.runFor(6500); // 不点重试，只让资料库自动轮询。
    expect(state.writes).toEqual([`/${files}/file/analyses`]);
    expect(pins).toBe(1);
    try {
      await expect(pill).toHaveText("笔记已生成");
      await expect(list.locator(".file-pin")).toHaveText("置顶");
    } finally {
      await receiptHistory(state, `置顶 ${pins} 次；后端 ${state.task.status}；资料库 ${await pill.textContent()}`);
    }
  });
}

for (const kind of ["video", "document"] as const) {
  test(`${kind} 同编号继续时，离页迟到的旧终态不能覆盖精确进度`, async ({ page }) => {
    const state = await workspace(page, kind);
    state.listStatus = "paused"; state.failures = 1;
    await page.clock.install({ time: new Date("2026-10-27T00:00:00Z") });
    await page.clock.pauseAt(new Date("2026-10-27T00:00:01Z"));
    await page.goto("/#summary/file");
    await page.getByRole("button", { name: "继续处理", exact: true }).click();
    await expect(page.getByText("操作已接受，正在同步状态", { exact: true })).toBeVisible();
    await expect.poll(() => state.reads).toBe(1);
    await page.locator(".detail-back").focus(); await page.keyboard.press("Enter");
    const pill = page.locator(".file-list .status-pill");
    await expect(pill).toHaveText("已停止");
    await page.clock.runFor(2100);
    await expect(pill).toHaveText("处理中");
    state.failures = 1;
    await page.clock.runFor(2100);
    await expect.poll(() => state.reads).toBe(3);
    await expect(pill).toHaveText("处理中");
    state.listStatus = ""; state.task.status = "succeeded";
    await page.clock.runFor(2100);
    await expect(pill).toHaveText("笔记已生成");
    await page.clock.runFor(6500);
    expect(state.reads).toBe(3);
    expect(state.writes).toEqual([kind === "video" ? "/tasks/tracked/resume" : "/document-tasks/tracked/resume"]);
    await receiptHistory(state, "同编号继续；列表两次返回旧 paused，第二次精确读取失败也不倒退；新终态出现后结束读取");
  });
}

test("未收到写回执时只重新查资料，不编造新任务", async ({ page }) => {
  const state = await workspace(page, "video"); state.latest = false; state.dropWrite = true;
  await page.clock.install();
  await page.goto("/#summary/file");
  await page.getByRole("button", { name: "开始处理", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: "生成笔记", exact: true }).click();
  await expect(page.getByRole("alert").filter({ hasText: "暂时无法确认提交结果" })).toBeVisible();
  await expect.poll(() => state.lists).toBeGreaterThan(1);
  await page.clock.runFor(12000);
  expect(state.reads).toBe(0);
  expect(state.writes).toEqual(["/videos/file/analyses"]);
  const index = state.traffic.indexOf("POST /videos/file/analyses");
  const recovery = state.traffic.slice(index + 1).filter(item => item !== "POST /diagnostics/client-errors");
  expect(recovery).toContain("GET /videos");
  expect(recovery.every(item => item.startsWith("GET "))).toBe(true);
  await receiptHistory(state, "POST 断线，回读资料仍无最新任务，页面明确提示未知；没有精确任务查询和第二次建任务");
});

test("只提取成功且 task_id 为空，不交接生成任务", async ({ page }) => {
  const state = await workspace(page, "document"); state.latest = false;
  state.extraction = { source_id: "file", document_id: "file", status: "running", task_id: null, parser: "local", progress: {}, error: null };
  await page.clock.install();
  await page.goto("/#summary/file");
  await expect(page.getByRole("region", { name: "文档提取进度" })).toBeVisible();
  state.extraction.status = "done";
  await page.clock.runFor(2100);
  await expect(page.getByRole("button", { name: "生成笔记", exact: true })).toBeEnabled();
  await page.clock.runFor(6500);
  expect(state.traffic.filter(item => item.includes("/document-tasks/"))).toEqual([]);
  expect(state.writes).toEqual([]);
  await receiptHistory(state, "仅提取完成，可手动生成；task_id 为 null，没有访问生成任务端点");
});
