import { chromium, expect } from "@playwright/test";

const [url, taskId, ...chapterIds] = process.argv.slice(2);
const base = new URL(url || "http://127.0.0.1:18321");
if (base.protocol !== "http:" || base.hostname !== "127.0.0.1" || !taskId || !chapterIds.length) {
  throw new Error("请运行 node frontend/scripts/check-video-note-seeks.mjs http://127.0.0.1:18321 TASK_ID C8 [C10]");
}

const clock = seconds => `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;
const browser = await chromium.launch();
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 871 } });
  await page.route("**/api/v1/**", route => ["GET", "HEAD"].includes(route.request().method()) ? route.continue() : route.abort());
  const response = await page.request.get(new URL(`/api/v1/analyses/${taskId}`, base).href);
  expect(response.ok()).toBe(true);
  const result = await response.json();
  await page.goto(new URL(`/#summary/${result.video_id}?task=${taskId}`, base).href);
  const media = page.locator("video");
  await expect.poll(() => media.evaluate(video => video.readyState)).toBeGreaterThan(0);
  await media.evaluate(video => video.pause());
  const report = [];
  for (const id of chapterIds) {
    const chapter = result.chapters.find(item => item.chapter_id === id);
    expect(chapter).toBeDefined();
    const mark = page.locator(`#note-block-${id}`);
    await expect(mark.locator(".note-markdown")).toBeVisible();
    const ranges = chapter.time_ranges ?? [chapter];
    const buttons = mark.locator(".time-button");
    await expect(buttons).toHaveCount(ranges.length);
    for (const [index, span] of ranges.entries()) {
      const from = clock(span.start_seconds);
      const label = `${from}–${clock(span.end_seconds)}`;
      await expect(buttons.nth(index)).toContainText(label);
      await buttons.nth(index).click();
      await expect(page.locator(".player-caption")).toContainText(`已定位至 ${from}`);
      await expect.poll(() => media.evaluate((video, seconds) => video.seeking ? Infinity : Math.abs(video.currentTime - seconds),
        span.start_seconds)).toBeLessThan(0.05);
      const currentTime = await media.evaluate(video => video.currentTime);
      await page.getByRole("button", { name: "回到笔记" }).click();
      await expect(mark).toBeFocused();
      report.push({ chapter_id: id, label, current_time: currentTime });
    }
  }
  console.log(JSON.stringify({ task_id: taskId, format_version: result.format_version, seeks: report }, null, 2));
} finally {
  await browser.close();
}
