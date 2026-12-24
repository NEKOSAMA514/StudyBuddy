import { expect, test } from "@playwright/test";
import { randomUUID } from "node:crypto";
import type { MatrixSpec } from "../src/notes/MatrixVisual";

const base: MatrixSpec = {
  kind:"matrix", question:"两种操作怎样改变阵列形状？", anchor:"The original table has 12×3 cells.",
  input:"A", rows:12, columns:3, evidence:["A has 12×3 cells.","A + 2 changes each element.","A.sum(axis=1) sums each row."],
  operations:[{mode:"preserve",label:"A + 2",evidence:"A + 2 changes each element."},
    {mode:"collapse_columns",label:"A.sum(axis=1)",evidence:"A.sum(axis=1) sums each row."}],
};

test("matrix uses matching row and column geometry, not invented values", async ({page,request}) => {
  expect((await (await request.get("/__test__/identity")).json()).fake_services_used).toBe(true);
  expect((await request.put("/api/v1/settings/model", {data:{token:"test-only",stream:false}})).ok()).toBe(true);
  await page.goto("/#summary");
  await page.getByLabel("选择本地文件",{exact:true}).setInputFiles({name:`matrix-${randomUUID()}.txt`, mimeType:"text/plain",buffer:Buffer.from(base.anchor)});
  await page.getByRole("button",{name:"开始处理",exact:true}).click();
  const dialog = page.getByRole("dialog",{name:"生成笔记"});
  await dialog.getByRole("radio",{name:"简洁笔记"}).check();
  await dialog.getByRole("button",{name:"生成笔记",exact:true}).click();
  await expect(page.locator("#document-notes .note-markdown").first()).toBeVisible({timeout:25000});
  let replay = base;
  await page.route(/\/api\/v1\/document-analyses\/[^/?]+$/, async route => {
    const response = await route.fetch({maxRetries:2});
    const result = await response.json();
    result.chapters[0].markdown = replay.anchor;
    result.chapters[0].visuals = [replay];
    await route.fulfill({response,json:result});
  });
  await page.reload();
  const figure = page.locator('figure[data-visual-kind="matrix"]');
  await expect(figure).toBeVisible();
  const preserved = figure.locator('svg[data-mode="preserve"]');
  await expect(preserved.locator('[data-array="input"] rect')).toHaveCount(9);
  await expect(preserved.locator('[data-array="output"] rect')).toHaveCount(9);
  const reduced = figure.locator('svg[data-mode="collapse_columns"]');
  await expect(reduced.locator('[data-array="output"] rect')).toHaveCount(3);
  expect(await reduced.locator('.matrix-mapping line').evaluateAll(lines => lines.every(line => line.getAttribute('y1') === line.getAttribute('y2')))).toBe(true);
  await expect(figure).toContainText('12 项');
  await expect(figure).toContainText('表示中间位置省略');
  await figure.screenshot({path:test.info().outputPath('matrix-desktop.png'),animations:'disabled'});
  await page.setViewportSize({width:375,height:812});
  expect(await figure.evaluate(el => el.scrollWidth <= el.clientWidth+1)).toBe(true);
  await figure.screenshot({path:test.info().outputPath('matrix-mobile.png'),animations:'disabled'});
  await figure.locator('.inline-visual-evidence > summary').click();
  await expect(figure.getByText('A.sum(axis=1) sums each row.',{exact:true})).toBeVisible();
  replay = {...base,operations:[{mode:'collapse_rows',label:'A.sum(axis=0)',evidence:'A.sum(axis=0) sums each column.'}]};
  await page.reload();
  const columnReduced = figure.locator('svg[data-mode="collapse_rows"]');
  await expect(columnReduced.locator('[data-array="output"] rect')).toHaveCount(3);
  expect(await columnReduced.locator('.matrix-mapping line').evaluateAll(lines => lines.every(line => line.getAttribute('x1') === line.getAttribute('x2')))).toBe(true);
  await expect(figure).toContainText('3 项');
  replay = {...base,columns:-1};
  await page.reload();
  await expect(figure).toHaveCount(0);
  await expect(page.locator('#document-notes .note-markdown').first()).toContainText(base.anchor);
});
