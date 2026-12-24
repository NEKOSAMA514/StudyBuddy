import { expect, test } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";

test("interpretation labels its conclusions and exposes each separate original quote", async ({ page, request }) => {
  expect((await (await request.get("/__test__/identity")).json()).fake_services_used).toBe(true);
  expect((await request.put("/api/v1/settings/model", { data: { token: "test-only", stream: false } })).ok()).toBe(true);
  const fixture = JSON.parse(readFileSync("../backend/tests/fixtures/inline-visual-note.json", "utf8"));
  await page.goto("/#summary");
  await page.getByLabel("选择本地文件", { exact: true }).setInputFiles({
    name: "interpretation-" + randomUUID() + ".txt", mimeType: "text/plain",
    buffer: Buffer.from(fixture.visuals.map((v: {evidence:string}) => v.evidence).join(" ")),
  });
  await page.getByRole("button", { name: "开始处理", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "生成笔记" });
  await dialog.getByRole("radio", { name: "简洁笔记" }).check();
  await dialog.getByRole("button", { name: "生成笔记", exact: true }).click();
  await expect(page.locator("#document-notes .note-markdown").first()).toBeVisible({timeout: 25000});
  const nodes = ["陌生目标地址", "广播寻找", "来源端口学习", "目标回包", "记录地址映射", "已知目标地址", "查地址表", "定向转发"];
  const edge = (a:number, b:number, label:string, evidence:string) => ({source: nodes[a], target:nodes[b], label, evidence});
  const visual = { kind:"interpretation", question:"交换机怎样从广播变为定向转发？", anchor:"交换机学习机制示例", nodes, edges:[
    edge(0,1,"尚无法确定端口","未找到目的地址就发送给所有人。"),
    edge(1,2,"获得来源信息","交换机记录发送设备的信息。"),
    edge(1,3,"等待回应","设备会响应这个数据包。"),
    edge(2,4,"建立映射","记录来源地址对应端口。"),
    edge(3,4,"补充映射","响应之后记录响应设备的信息。"),
    edge(4,5,"下次可识别","下次发送时表里就有映射关系。"),
    edge(5,6,"查表获得端口","查表看设备连接在五号端口上。"),
    edge(6,7,"转发到指定端口","把数据包从五号口直接丢出去。"),
    edge(4,6,"提供查找依据","表中记录设备地址和对应端口。"),
    edge(7,2,"持续学习","经过的数据包携带的信息会被记录。"),
  ]};
  // This tests the production reader against a persisted payload shape; no model call.
  await page.route(/\/api\/v1\/document-analyses\/[^/?]+$/, async route => {
    const response = await route.fetch(); const result = await response.json();
    result.chapters[0].markdown = visual.anchor; result.chapters[0].visuals = [visual];
    await route.fulfill({response, json: result});
  });
  await page.reload();
  const graph = page.locator('figure[data-visual-kind="interpretation"]');
  await expect(graph).toContainText("解读关系图");
  await expect(graph).toContainText("并非材料原话");
  await expect(graph.locator('[data-graph-node]')).toHaveCount(nodes.length);
  await expect(graph.locator('[data-graph-edge]')).toHaveCount(visual.edges.length);
  const relations = graph.getByRole("list", {name:"解读关系说明"});
  await expect(relations).toBeVisible();
  for (const [i, e] of visual.edges.entries()) {
    const row = relations.getByRole("listitem").nth(i);
    await expect(row).toContainText(e.source);
    await expect(row).toContainText(e.target);
    await expect(row).toContainText(e.label);
    await expect(row.getByText(e.evidence,{exact:true})).toBeHidden();
    await row.locator("summary").click();
    await expect(row.getByText(e.evidence,{exact:true})).toBeVisible();
    await row.locator("summary").click();
  }
  await expect(graph.getByRole("button", {name:"跟随影响"})).toHaveCount(0);
  await graph.screenshot({path:test.info().outputPath("interpretation-desktop.png"), animations:"disabled"});
  await page.setViewportSize({width:375,height:812});
  await expect(relations).toBeVisible();
  expect(await graph.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  const last = relations.getByRole("listitem").last();
  await last.locator("summary").click();
  await page.waitForTimeout(2500);
  await expect(last.getByText(visual.edges.at(-1)!.evidence,{exact:true})).toBeVisible();
  await graph.screenshot({path:test.info().outputPath("interpretation-mobile.png"), animations:"disabled"});
});
