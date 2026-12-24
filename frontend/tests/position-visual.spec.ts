import { expect, test } from "@playwright/test";
import { randomUUID } from "node:crypto";
import type { PositionSpec } from "../src/notes/RelativePosition";

const base:PositionSpec={kind:"position",question:"这些形状的位置有何区别？",anchor:"These are qualitative positions around a common reference.",reference:"标杆",observer:"观察者",evidence:["甲像更靠近观察者，并横向伸长。","乙像在标杆上方，并竖向伸长。"],items:[{label:"甲像",position:"nearer",shape:"horizontal",evidence:"甲像更靠近观察者，并横向伸长。"},{label:"乙像",position:"above",shape:"vertical",evidence:"乙像在标杆上方，并竖向伸长。"}]};

test.afterEach(async({page})=>{await page.unrouteAll({behavior:'wait'});});

test("relative location and cluster regions are independently drawn without fictitious measurements",async({page,request})=>{
  expect((await (await request.get('/__test__/identity')).json()).fake_services_used).toBe(true);
  expect((await request.put('/api/v1/settings/model',{data:{token:'test-only',stream:false}})).ok()).toBe(true);
  await page.goto('/#summary');
  await page.getByLabel('选择本地文件',{exact:true}).setInputFiles({name:`position-${randomUUID()}.txt`,mimeType:'text/plain',buffer:Buffer.from(base.anchor)});
  await page.getByRole('button',{name:'开始处理',exact:true}).click();
  const dialog=page.getByRole('dialog',{name:'生成笔记'});
  await dialog.getByRole('radio',{name:'简洁笔记'}).check();
  await dialog.getByRole('button',{name:'生成笔记',exact:true}).click();
  await expect(page.locator('#document-notes .note-markdown').first()).toBeVisible({timeout:25000});
  let replay=base;
  let replayMarkdown=base.anchor;
  let snapshot:Promise<any>|undefined;
  await page.route(/\/api\/v1\/document-analyses\/[^/?]+$/,async route=>{
    // Cache immutable JSON, not an APIResponse that can be disposed when
    // polling or a reload overlaps the browser context teardown.
    snapshot ??= route.fetch({maxRetries:2}).then(response=>response.json());
    const result=structuredClone(await snapshot);
    result.chapters[0].markdown=replayMarkdown;result.chapters[0].visuals=[replay];
    await route.fulfill({json:result});
  });
  await page.reload();
  const f=page.locator('figure[data-visual-kind="position"]');
  await expect(f).toBeVisible();
  await expect(f.locator('svg[data-position="above"]')).toHaveAttribute('aria-label',/在标杆上方/);
  expect(await f.innerText()).not.toContain('在标杆上方');
  expect(await f.innerText()).not.toContain(base.question);
  const near=f.locator('svg[data-position="nearer"] .position-shape');
  const above=f.locator('svg[data-position="above"] .position-shape');
  expect(await near.evaluate(el=>el.getAttribute('y1')===el.getAttribute('y2'))).toBe(true);
  expect(await above.evaluate(el=>el.getAttribute('x1')===el.getAttribute('x2'))).toBe(true);
  await f.screenshot({path:test.info().outputPath('position-desktop.png'),animations:'disabled'});
  await page.setViewportSize({width:375,height:812});
  expect(await f.evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBe(true);
  const panels=f.locator('.position-panel');
  const first=await panels.nth(0).boundingBox(), second=await panels.nth(1).boundingBox();
  expect(first && second && Math.abs(first.y-second.y)<2 && second.x>first.x).toBe(true);
  await f.screenshot({path:test.info().outputPath('position-mobile.png'),animations:'disabled'});
  replay={...base,reference:'中心',observer:undefined,items:[{label:'甲组',position:'away',shape:'cluster',evidence:'甲组密集且偏离中心。'},{label:'乙组',position:'near',shape:'cluster',evidence:'乙组集中在中心附近。'}]};
  await page.reload();
  await expect(f.locator('.position-cluster')).toHaveCount(2);
  expect(await f.locator('.position-cluster').evaluateAll(nodes=>nodes.every(n=>n.getAttribute('rx')===nodes[0].getAttribute('rx')&&n.getAttribute('ry')===nodes[0].getAttribute('ry')))).toBe(true);
  await expect(f.locator('.position-mark')).toHaveCount(0);
  await expect(f).toContainText('非实测点');
  await f.screenshot({path:test.info().outputPath('cluster-mobile.png'),animations:'disabled'});
  replay={...base,observer:undefined};await page.reload();
  await expect(f).toHaveCount(0);

  // A server-certified exact, plain-text sentence range is rendered in place;
  // emphasis and additional explanation on either side must remain visible.
  const source=base.items.map(i=>i.evidence).join('');
  const prefix='前面的解释。**重要术语**。';
  const suffix='后面的适用条件仍然必须阅读。';
  replay={...base,anchor:source,presentation:{mode:'replace',source}};
  replayMarkdown=prefix+source+suffix;
  await page.setViewportSize({width:1280,height:871});
  await page.reload();
  const context=page.locator('#document-notes .note-markdown').first();
  await expect(f).toHaveCount(1);
  await expect(context.getByText('重要术语',{exact:true})).toBeVisible();
  await expect(context).toContainText(suffix);
  expect(await context.innerText()).not.toContain(source);
  const alternate=context.locator('.inline-visual-alternate');
  await expect(alternate).toHaveCount(1);
  await expect(alternate.locator('.inline-visual-evidence')).toHaveCount(0);
  await context.screenshot({path:test.info().outputPath('replace-desktop-context.png'),animations:'disabled'});
  await page.setViewportSize({width:375,height:812});
  expect(await alternate.evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBe(true);
  await context.screenshot({path:test.info().outputPath('replace-mobile-context.png'),animations:'disabled'});
  await alternate.getByRole('button',{name:'查看这两句原文'}).click();
  await expect(context.getByText(source,{exact:true})).toBeVisible();
  await expect(f).toHaveCount(0);
  await context.screenshot({path:test.info().outputPath('replace-original-context.png'),animations:'disabled'});
  await page.waitForTimeout(2600);
  await expect(context.getByText(source,{exact:true})).toBeVisible();
  await alternate.getByRole('button',{name:'看图'}).click();
  await expect(f).toHaveCount(1);
  expect(await context.innerText()).not.toContain(source);
  await page.reload();
  await expect(f).toHaveCount(1);
  await expect(context).toContainText(suffix);

  // Duplicated, stale, or arbitrary source metadata never hides prose or
  // appends a second visual intended as a replacement.
  replayMarkdown=prefix+source+suffix+'\n\n'+source;
  await page.reload(); await expect(f).toHaveCount(0);
  await expect(context).toContainText(source);
  replayMarkdown=prefix+source+suffix;
  replay={...replay,anchor:source+suffix,presentation:{mode:'replace',source:source+suffix}};
  await page.reload(); await expect(f).toHaveCount(0);
  await expect(context).toContainText(source+suffix);

  // For adjacent conditional cases, the drawing illustrates geometry only.
  // The original ordered result labels remain in the surrounding prose.
  const cases:PositionSpec['items']=[
    {label:'稳定性好而准确性不一定好',position:'away',shape:'cluster',evidence:'若甲群很密集但整体偏离中心，说明稳定性好而准确性不一定好；'},
    {label:'准确性高，同时稳定性也高',position:'near',shape:'cluster',evidence:'若乙群集中在中心附近，则准确性高，同时稳定性也高。'}];
  const comparison=cases.map(i=>i.evidence).join('');
  replay={...base,reference:'中心',observer:undefined,evidence_source:'note',question:'两种集中范围相对中心有何不同？',anchor:comparison,items:cases,evidence:cases.map(i=>i.evidence),presentation:{mode:'compare',source:comparison}};
  replayMarkdown='用两个范围作对照：'+comparison+'其他说明仍然可见。';
  await page.reload();
  await expect(f).toHaveCount(1);
  await expect(f.locator('.position-panel strong')).toHaveText(['第一种','第二种']);
  expect(await f.innerText()).not.toContain(cases[0].label);
  expect(await f.innerText()).not.toContain(cases[1].label);
  expect(await context.innerText()).toContain(comparison);
  await expect(context).toContainText('其他说明仍然可见。');
  await expect(context.locator('.inline-visual-alternate')).toHaveCount(0);
  await context.screenshot({path:test.info().outputPath('comparison-mobile-context.png'),animations:'disabled'});
  await page.setViewportSize({width:1280,height:871});
  await context.screenshot({path:test.info().outputPath('comparison-desktop-context.png'),animations:'disabled'});
  replay={...replay,items:[...cases].reverse()};
  await page.reload(); await expect(f).toHaveCount(0);
  expect(await context.innerText()).toContain(comparison);
});
