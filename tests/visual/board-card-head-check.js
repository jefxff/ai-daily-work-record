// 看板卡片：快捷动作移到右上角、与部门同一基线、部门与正文之间的发丝线
//
//   node board-card-head-check.js
//   先起临时服务：manage.py runserver 127.0.0.1:18081 --noreload
const { firefox } = require('@playwright/test');
const path = require('path');
const fs = require('fs');

const BASE = process.env.BASE_URL || 'http://127.0.0.1:18081';
const SESSION = process.env.SESSION || '';
const SHOT_DIR = path.join(__dirname, '..', '..', '.shot', 'board-card-head');
fs.mkdirSync(SHOT_DIR, { recursive: true });

const out = [];
function check(name, ok, detail) {
  out.push({ name, ok, detail });
  console.log((ok ? 'PASS ' : 'FAIL ') + name + (detail ? ' — ' + detail : ''));
}

(async () => {
  const browser = await firefox.launch();
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
  await ctx.addCookies([{ name: 'sessionid', value: SESSION, domain: '127.0.0.1', path: '/' }]);
  const page = await ctx.newPage();
  const errors = [];
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
  page.on('pageerror', (e) => errors.push(String(e)));

  await page.goto(BASE + '/daily_record/', { waitUntil: 'domcontentloaded' });
  await page.click('.dr-view-tabs [data-view="board"]');
  await page.waitForSelector('.dr-board__grid');

  const geo = await page.$$eval('.dr-board__card', (cards) => cards.slice(0, 4).map((c) => {
    const head = c.querySelector('.dr-board__card-head');
    const dept = c.querySelector('.dr-board__card-dept');
    const acts = c.querySelector('.dr-board__actions');
    const cr = c.getBoundingClientRect();
    const d = dept.getBoundingClientRect();
    const a = acts ? acts.getBoundingClientRect() : null;
    const cs = getComputedStyle(head, '::after');
    return {
      deptMid: +(d.top + d.height / 2).toFixed(1),
      actsMid: a ? +(a.top + a.height / 2).toFixed(1) : null,
      deptLeftGap: +(d.left - cr.left).toFixed(1),
      actsRightGap: a ? +(cr.right - a.right).toFixed(1) : null,
      actionsInHead: head.contains(acts),
      btnCount: acts ? acts.querySelectorAll('[data-board-act]').length : 0,
      actsTopRatio: a ? +(((a.top + a.height / 2) - cr.top) / cr.height).toFixed(2) : null,
      rule: { content: cs.content, height: cs.height, opacity: cs.opacity, bg: cs.backgroundColor },
    };
  }));

  const withActions = geo.filter((g) => g.btnCount > 0);
  check('动作按钮已放进卡片头行', withActions.every((g) => g.actionsInHead) && withActions.length > 0,
    withActions.length + ' 张有动作的卡片');
  check('三个动作仍在头行内', withActions.every((g) => g.btnCount === 3),
    withActions.map((g) => g.btnCount).join(','));
  check('按钮与部门垂直居中对齐（≤1.5px）',
    withActions.every((g) => Math.abs(g.deptMid - g.actsMid) <= 1.5),
    withActions.map((g) => g.deptMid + '/' + g.actsMid).join(' | '));
  check('按钮位于卡片上半部（不再贴底）', withActions.every((g) => g.actsTopRatio < 0.2),
    withActions.map((g) => g.actsTopRatio).join(','));
  // 卡片自带 1px 描边，量到 11px = 描边 + 10px 内边距，两侧相等即对称
  check('左右边距对称（部门与按钮到卡边等距）',
    withActions.every((g) => Math.abs(g.deptLeftGap - g.actsRightGap) < 1 && g.deptLeftGap >= 10),
    withActions.map((g) => g.deptLeftGap + '/' + g.actsRightGap).join(' | '));

  const rule = geo[0].rule;
  check('部门与正文之间有 1px 发丝线', rule.content !== 'none' && rule.height === '1px', JSON.stringify(rule));
  check('分割线颜色轻、不重（不下沉到描边色）',
    rule.opacity === '0.7', 'opacity=' + rule.opacity + ' bg=' + rule.bg);

  // 间距：部门行底 → 正文首行，确认不是贴在一起
  const gap = await page.$$eval('.dr-board__card', (cards) => {
    const c = cards.find((x) => x.querySelector('.dr-board__card-head') && x.querySelector('.dr-board__card-text'));
    const d = c.querySelector('.dr-board__card-dept').getBoundingClientRect();
    const t = c.querySelector('.dr-board__card-text').getBoundingClientRect();
    return +(t.top - d.bottom).toFixed(1);
  });
  check('部门与正文之间留有呼吸（≥10px）', gap >= 10, gap + 'px');

  const card = page.locator('.dr-board__card').first();
  await card.scrollIntoViewIfNeeded();
  await card.screenshot({ path: path.join(SHOT_DIR, 'card-head.png') });
  await page.locator('.dr-board__col--doing').first().screenshot({ path: path.join(SHOT_DIR, 'col-doing.png') });

  // 面板仍从卡片内展开，且不与头行重叠
  const target = page.locator('.dr-board__card', {
    has: page.locator('a[href$="/daily_record/detail/325/"]'),
  }).first();
  await target.locator('[data-board-act="followup"]').click();
  await page.waitForSelector('.dr-board__pop[data-board-form="followup"]');
  const overlap = await target.evaluate((c) => {
    const h = c.querySelector('.dr-board__card-head').getBoundingClientRect();
    const p = c.querySelector('.dr-board__pop').getBoundingClientRect();
    return { gap: +(p.top - h.bottom).toFixed(1), inside: p.top >= h.bottom };
  });
  check('展开面板在头行下方且不重叠', overlap.inside, JSON.stringify(overlap));
  await target.screenshot({ path: path.join(SHOT_DIR, 'card-pop.png') });
  await page.keyboard.press('Escape');

  // 完成列同样有头行与分割线，只是没有动作
  await page.click('[data-board-toggle-done]');
  await page.waitForTimeout(200);
  const doneHead = await page.$eval('.dr-board__col--done .dr-board__card', (c) => ({
    hasHead: !!c.querySelector('.dr-board__card-head'),
    btn: c.querySelectorAll('[data-board-act]').length,
  }));
  check('完成卡片：有头行、无动作按钮', doneHead.hasHead && doneHead.btn === 0, JSON.stringify(doneHead));
  await page.screenshot({ path: path.join(SHOT_DIR, 'board-done-1440.png'), fullPage: true });
  await page.click('[data-board-toggle-done]');

  for (const w of [1024, 768]) {
    await page.setViewportSize({ width: w, height: 900 });
    await page.waitForTimeout(250);
    const m = await page.evaluate(() => ({ doc: document.documentElement.scrollWidth, win: window.innerWidth }));
    check(w + ' 无横向溢出', m.doc <= m.win + 1, JSON.stringify(m));
    await page.screenshot({ path: path.join(SHOT_DIR, 'board-' + w + '.png'), fullPage: true });
  }

  // 头行在整卡链接之外，点部门那一行的空白处仍要能进详情
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.waitForTimeout(200);
  const href = await page.$eval('.dr-board__card', (c) => c.querySelector('.dr-board__card-link').href);
  await page.locator('.dr-board__card-dept').first().click();
  await page.waitForTimeout(600);
  check('点部门一行进入详情', page.url().indexOf('/daily_record/detail/') > -1,
    page.url().replace(BASE, '') + ' ← ' + href.replace(BASE, ''));

  check('无前端报错', errors.length === 0, errors.slice(0, 3).join(' | '));
  await browser.close();
  const bad = out.filter((r) => !r.ok);
  console.log('\n' + (out.length - bad.length) + '/' + out.length + ' 通过');
  process.exit(bad.length ? 1 : 0);
})().catch((e) => { console.error('SCRIPT ERROR', e); process.exit(2); });
