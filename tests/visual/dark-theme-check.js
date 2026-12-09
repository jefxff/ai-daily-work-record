// 每日记录模块 · 深色主题可读性回归
//
//   SESSION=<sessionid> node dark-theme-check.js
//   先起临时服务：manage.py runserver 127.0.0.1:18081 --noreload
//
// 判定口径：模块根容器（.dr-detail / .dr-form / .dr-board / .dr-calendar）内的
// 文字，若自身背景不是浅色、前景亮度又低于阈值，就算「深底深字」——
// 这是深色主题下最典型的坏味道（页面外壳 body 是固定 #212529，组件不显式落色就会中招）。
const { firefox } = require('@playwright/test');
const path = require('path');
const fs = require('fs');

const BASE = process.env.BASE_URL || 'http://127.0.0.1:18081';
const SESSION = process.env.SESSION || '';
const RECORD_ID = process.env.RECORD_ID || '325';
const SHOT_DIR = path.join(__dirname, '..', '..', '.shot', 'dark-theme');
fs.mkdirSync(SHOT_DIR, { recursive: true });

const results = [];
function check(name, ok, detail) {
  results.push({ name, ok, detail });
  console.log((ok ? 'PASS ' : 'FAIL ') + name + (detail ? ' — ' + detail : ''));
}

const SCAN = (roots) => {
  const lum = (rgb) => 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2];
  const parse = (s) => {
    const m = (s || '').match(/\d+/g);
    return m && m.length >= 3 ? m.slice(0, 3).map(Number) : null;
  };
  const bad = [];
  roots.forEach((sel) => {
    document.querySelectorAll(sel + ' *').forEach((el) => {
      if (!el.textContent || !el.textContent.trim() || el.children.length > 2) return;
      // 读屏专用文本被裁成 1px，肉眼不可见，不参与对比判定
      if (el.closest('.visually-hidden, [aria-hidden="true"]')) return;
      const cs = getComputedStyle(el);
      if (cs.visibility === 'hidden' || cs.display === 'none' || +cs.opacity === 0) return;
      const fg = parse(cs.color);
      const bg = parse(cs.backgroundColor);
      if (!fg) return;
      const lightBg = bg && bg.length === 3 && lum(bg) > 120;
      // 主按钮：深字落在主色浅底上，是设计如此，不算问题
      const onPrimary = el.closest('.btn-primary, .dr-board__pop-submit');
      if (!lightBg && !onPrimary && lum(fg) < 120) {
        bad.push((el.className || el.tagName).toString().slice(0, 36) + ' :: ' + el.textContent.trim().slice(0, 18));
      }
    });
  });
  return bad;
};

const PAGES = [
  ['detail', '/daily_record/detail/' + RECORD_ID + '/', null, ['.dr-detail']],
  ['add', '/daily_record/add/', null, ['.dr-form']],
  ['edit', '/daily_record/edit/' + RECORD_ID + '/', null, ['.dr-form']],
  ['list', '/daily_record/', null, ['.dr-table', '.dr-page-head']],
  ['board', '/daily_record/', async (p) => {
    await p.click('.dr-view-tabs [data-view="board"]');
    await p.waitForSelector('.dr-board__grid');
  }, ['.dr-board']],
  ['calendar', '/daily_record/', async (p) => {
    await p.click('.dr-view-tabs [data-view="calendar"]');
    await p.waitForSelector('.dr-cal__grid');
  }, ['.dr-calendar']],
];

(async () => {
  const browser = await firefox.launch();
  const ctx = await browser.newContext({ viewport: { width: 1200, height: 1000 } });
  await ctx.addCookies([{ name: 'sessionid', value: SESSION, domain: '127.0.0.1', path: '/' }]);
  const page = await ctx.newPage();
  await page.addInitScript(() => {
    try { localStorage.setItem('adw-theme', 'dark'); } catch (e) {}
  });
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));

  for (const [name, url, prep, roots] of PAGES) {
    await page.goto(BASE + url, { waitUntil: 'domcontentloaded' });
    await page.waitForTimeout(300);
    if (prep) { await prep(page); await page.waitForTimeout(250); }
    const theme = await page.evaluate(() => document.documentElement.getAttribute('data-theme'));
    const bad = await page.evaluate(SCAN, roots);
    check('深色主题 · ' + name + ' 无深底深字', theme === 'dark' && bad.length === 0,
      theme !== 'dark' ? 'theme=' + theme : (bad.length ? bad.slice(0, 4).join(' | ') : 'root=' + roots.join(',')));
    await page.screenshot({ path: path.join(SHOT_DIR, name + '.png') });
  }

  // 看板卡片内展开面板：面板底色与文字同样要成对
  await page.goto(BASE + '/daily_record/', { waitUntil: 'domcontentloaded' });
  await page.click('.dr-view-tabs [data-view="board"]');
  await page.waitForSelector('.dr-board__grid');
  await page.locator('.dr-board__act[data-board-act="status"]').first().click();
  await page.waitForSelector('.dr-board__pop[data-board-form="status"]');
  const popBad = await page.evaluate(SCAN, ['.dr-board__pop']);
  check('深色主题 · 卡片面板文字可读', popBad.length === 0, popBad.slice(0, 4).join(' | '));
  await page.keyboard.press('Escape');

  check('无 JS 报错', errors.length === 0, errors.slice(0, 2).join(' | '));
  await browser.close();
  const bad = results.filter((r) => !r.ok);
  console.log('\n' + (results.length - bad.length) + '/' + results.length + ' 通过');
  process.exit(bad.length ? 1 : 0);
})().catch((e) => { console.error('SCRIPT ERROR', e); process.exit(2); });
