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
  let snapshot:Promise<any>|undefined;
  await page.route(/\/api\/v1\/document-analyses\/[^/?]+$/,async route=>{
    // Cache immutable JSON, not an APIResponse that can be disposed when
    // polling or a reload overlaps the browser context teardown.
    snapshot ??= route.fetch({maxRetries:2}).then(response=>response.json());
    const result=structuredClone(await snapshot);
    result.chapters[0].markdown=replay.anchor;result.chapters[0].visuals=[replay];
    await route.fulfill({json:result});
  });
  await page.reload();
  const f=page.locator('figure[data-visual-kind="position"]');
  await expect(f).toBeVisible();
  await expect(f).toContainText('在标杆上方');
  const near=f.locator('svg[data-position="nearer"] .position-shape');
  const above=f.locator('svg[data-position="above"] .position-shape');
  expect(await near.evaluate(el=>el.getAttribute('y1')===el.getAttribute('y2'))).toBe(true);
  expect(await above.evaluate(el=>el.getAttribute('x1')===el.getAttribute('x2'))).toBe(true);
  await f.screenshot({path:test.info().outputPath('position-desktop.png'),animations:'disabled'});
  await page.setViewportSize({width:375,height:812});
  expect(await f.evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBe(true);
  await f.screenshot({path:test.info().outputPath('position-mobile.png'),animations:'disabled'});
  replay={...base,reference:'中心',observer:undefined,items:[{label:'甲组',position:'away',shape:'cluster',evidence:'甲组密集且偏离中心。'},{label:'乙组',position:'near',shape:'cluster',evidence:'乙组集中在中心附近。'}]};
  await page.reload();
  await expect(f.locator('.position-cluster')).toHaveCount(2);
  expect(await f.locator('.position-cluster').evaluateAll(nodes=>nodes.every(n=>n.getAttribute('rx')===nodes[0].getAttribute('rx')&&n.getAttribute('ry')===nodes[0].getAttribute('ry')))).toBe(true);
  await expect(f.locator('.position-mark')).toHaveCount(0);
  await expect(f).toContainText('不是测量点');
  await f.screenshot({path:test.info().outputPath('cluster-mobile.png'),animations:'disabled'});
  replay={...base,observer:undefined};await page.reload();
  await expect(f).toHaveCount(0);
});
