// 统计各页面表头 sticky 位移情况（th 相对 thead 的下移量）
const { chromium } = require('@playwright/test');
const BASE = process.env.BASE_URL || 'http://127.0.0.1:8080';
const PAGES = (process.env.PROBE_PAGES || '/archive/,/daily_record/,/price_evaluation/,/archive/archives/21453/,/samples/samples/,/complaint/').split(',');
(async () => {
  const browser = await chromium.launch(process.env.CHROME_EXE ? { executablePath: process.env.CHROME_EXE } : {});
  const ctx = await browser.newContext({ viewport: { width: 1600, height: 900 } });
  const page = await ctx.newPage();
  await page.goto(BASE + '/accounts/login/', { waitUntil: 'domcontentloaded' });
  await page.fill('input[name=username]', process.env.PROBE_USER);
  await page.fill('input[name=password]', process.env.PROBE_PASS);
  await Promise.all([page.waitForNavigation(), page.click('button[type=submit]')]);
  for (const p of PAGES) {
    await page.goto(BASE + p, { waitUntil: 'networkidle' });
    const r = await page.evaluate(() => {
      const out = [];
      document.querySelectorAll('table').forEach((t, i) => {
        const thead = t.tHead; if (!thead) return;
        const th = thead.querySelector('th'); if (!th) return;
        const tr = t.tBodies[0] && t.tBodies[0].rows[0];
        const d = th.getBoundingClientRect().top - thead.getBoundingClientRect().top;
        // 最近的 overflow 裁剪祖先
        let clip = null, p = t.parentElement;
        while (p && p !== document.body) {
          const cs = getComputedStyle(p);
          if (['hidden', 'auto', 'scroll', 'clip'].includes(cs.overflowY) || ['hidden', 'auto', 'scroll', 'clip'].includes(cs.overflowX)) { clip = p.tagName + '.' + p.className + ' oy=' + cs.overflowY + ' ox=' + cs.overflowX; break; }
          p = p.parentElement;
        }
        out.push({ i, cls: t.className, disp: +d.toFixed(1), rows: t.tBodies[0] ? t.tBodies[0].rows.length : 0, clip });
      });
      return out;
    });
    console.log(p, JSON.stringify(r));
  }
  await browser.close();
})();
