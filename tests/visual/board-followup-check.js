// 每日记录看板：三个卡片快捷动作（状态与进度 / 加子任务 / 写跟进）验证
//
//   node board-followup-check.js
//
// 需要先起临时服务：manage.py runserver 127.0.0.1:18081 --noreload
// 会话通过 SESSION 环境变量注入，脚本不碰登录表单。
const { firefox } = require('@playwright/test');
const path = require('path');
const fs = require('fs');

const BASE = process.env.BASE_URL || 'http://127.0.0.1:18081';
const SESSION = process.env.SESSION || '';
const MARK = '看板验证-临时跟进';
const RECORD_ID = process.env.RECORD_ID || '325';
const SHOT_DIR = path.join(__dirname, '..', '..', '.shot', 'board-followup');
fs.mkdirSync(SHOT_DIR, { recursive: true });

const results = [];
function check(name, ok, detail) {
  results.push({ name, ok, detail });
  console.log((ok ? 'PASS ' : 'FAIL ') + name + (detail ? ' — ' + detail : ''));
}

(async () => {
  const browser = await firefox.launch();
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  await ctx.addCookies([{ name: 'sessionid', value: SESSION, domain: '127.0.0.1', path: '/' }]);
  const page = await ctx.newPage();
  const errors = [];
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
  page.on('pageerror', (e) => errors.push(String(e)));

  await page.goto(BASE + '/daily_record/', { waitUntil: 'domcontentloaded' });
  await page.click('.dr-view-tabs [data-view="board"]');
  await page.waitForSelector('.dr-board__grid');

  const cols = await page.$$eval('.dr-board__col', (els) => els.length);
  check('默认三列（完成列收起）', cols === 3, 'cols=' + cols);

  const acts = await page.$$eval('.dr-board__card', (cards) => {
    const first = cards[0];
    if (!first) return null;
    return Array.prototype.map.call(first.querySelectorAll('[data-board-act]'), (b) => ({
      kind: b.dataset.boardAct, title: b.title,
    }));
  });
  check('卡片三个动作：状态与进度 / 子任务 / 跟进', !!acts && acts.length === 3
    && acts.map((a) => a.kind).join(',') === 'status,subtask,followup', JSON.stringify(acts));
  check('动作按钮悬浮提示齐全', !!acts && acts.every((a) => a.title && a.title.indexOf('快捷') === 0),
    acts ? acts.map((a) => a.title).join(' | ') : '');

  const card = page.locator('.dr-board__card', {
    has: page.locator('a[href$="/daily_record/detail/' + RECORD_ID + '/"]'),
  }).first();
  await card.scrollIntoViewIfNeeded();
  const footBefore = (await card.locator('.dr-board__foot').innerText()).replace(/\s+/g, ' ');
  check('卡片底行同时显示子任务与跟进条数', /子任务/.test(footBefore) && /跟进/.test(footBefore), footBefore);

  // 写跟进面板
  await card.locator('[data-board-act="followup"]').click();
  await page.waitForSelector('.dr-board__pop[data-board-form="followup"]');
  const popTitle = await page.locator('.dr-board__pop-title').first().innerText();
  check('写跟进面板就地展开', popTitle === '写跟进', popTitle);
  await page.screenshot({ path: path.join(SHOT_DIR, '01-followup-panel.png') });

  await page.fill('.dr-board__pop[data-board-form="followup"] [name="content"]', MARK);
  await page.press('.dr-board__pop[data-board-form="followup"] [name="content"]', 'Enter');
  await page.waitForTimeout(800);
  const footAfter = (await card.locator('.dr-board__foot').innerText()).replace(/\s+/g, ' ');
  const beforeN = parseInt((footBefore.match(/(\d+)\s*跟进/) || [0, 0])[1], 10);
  const afterN = parseInt((footAfter.match(/(\d+)\s*跟进/) || [0, 0])[1], 10);
  check('跟进条数 +1 且面板已收起',
    afterN === beforeN + 1 && (await page.locator('.dr-board__pop[data-board-form="followup"]').count()) === 0,
    beforeN + ' → ' + afterN);

  // 状态与进度面板
  await card.locator('[data-board-act="status"]').click();
  await page.waitForSelector('.dr-board__pop[data-board-form="status"]');
  const statusTitle = await page.locator('.dr-board__pop-title').first().innerText();
  const chips = await page.$$eval('.dr-board__pop[data-board-form="status"] [data-board-status]',
    (els) => els.map((e) => e.textContent));
  const hasInput = await page.locator('.dr-board__pop[data-board-form="status"] [name="progress"]').count();
  check('状态面板含四态胶囊 + 进度输入', statusTitle === '更新状态与进度'
    && chips.join(',') === '未完成,进行中,受阻,完成' && hasInput === 1, statusTitle + ' | ' + chips.join(','));
  await page.screenshot({ path: path.join(SHOT_DIR, '02-status-panel.png') });

  // 精确进度：输入 65 保存 → 应落到「进行中」列，百分比 65%
  await page.fill('.dr-board__pop[data-board-form="status"] [name="progress"]', '65');
  await page.press('.dr-board__pop[data-board-form="status"] [name="progress"]', 'Enter');
  await page.waitForTimeout(800);
  const pctText = await card.locator('.dr-board__pct').innerText();
  check('数字进度保存后卡片显示 65%', pctText.trim() === '65%', pctText.trim());

  // 状态胶囊：受阻 → 卡片换列
  await card.locator('[data-board-act="status"]').click();
  await page.waitForSelector('.dr-board__pop[data-board-form="status"]');
  await page.click('.dr-board__pop[data-board-form="status"] [data-board-status="受阻"]');
  await page.waitForTimeout(800);
  const inBlocked = await page.locator('.dr-board__col--blocked .dr-board__card').filter({
    has: page.locator('a[href$="/daily_record/detail/' + RECORD_ID + '/"]'),
  }).count();
  check('选「受阻」后卡片落到受阻列', inBlocked === 1, 'count=' + inBlocked);

  await page.screenshot({ path: path.join(SHOT_DIR, '03-board-1440.png'), fullPage: true });

  // 完成列默认不出现，点按钮才展开
  const doneVisibleBefore = await page.locator('.dr-board__col--done').count();
  await page.click('[data-board-toggle-done]');
  await page.waitForTimeout(200);
  const doneVisibleAfter = await page.locator('.dr-board__col--done').count();
  check('完成列默认隐藏、按钮展开', doneVisibleBefore === 0 && doneVisibleAfter === 1,
    doneVisibleBefore + ' → ' + doneVisibleAfter);
  await page.click('[data-board-toggle-done]');

  for (const width of [1024, 768]) {
    await page.setViewportSize({ width, height: 900 });
    await page.waitForTimeout(250);
    const metrics = await page.evaluate(() => ({
      doc: document.documentElement.scrollWidth,
      win: window.innerWidth,
      cols: getComputedStyle(document.querySelector('.dr-board__grid')).gridTemplateColumns.split(' ').length,
    }));
    check(width + ' 无横向溢出', metrics.doc <= metrics.win + 1, JSON.stringify(metrics));
    await page.screenshot({ path: path.join(SHOT_DIR, '04-board-' + width + '.png'), fullPage: true });
  }

  check('无前端报错', errors.length === 0, errors.slice(0, 3).join(' | '));

  await browser.close();
  const failed = results.filter((r) => !r.ok);
  console.log('\n' + (results.length - failed.length) + '/' + results.length + ' 通过');
  process.exit(failed.length ? 1 : 0);
})().catch((e) => { console.error('SCRIPT ERROR', e); process.exit(2); });
