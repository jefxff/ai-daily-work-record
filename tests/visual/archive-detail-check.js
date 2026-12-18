// 档案详情页：借阅记录/操作历史 渲染可见性核查
//   node archive-detail-check.js
const { chromium } = require('@playwright/test');
const path = require('path');
const fs = require('fs');

const BASE = process.env.BASE_URL || 'http://127.0.0.1:8080';
const USER = process.env.PROBE_USER || '';
const PASS = process.env.PROBE_PASS || '';
const PK = process.env.PROBE_PK || '21453';
const OUT = path.join(__dirname, '..', '..', '.shot', 'archive-detail');
fs.mkdirSync(OUT, { recursive: true });

(async () => {
  const browser = await chromium.launch(process.env.CHROME_EXE ? { executablePath: process.env.CHROME_EXE } : {});
  for (const vp of [{ width: 1600, height: 900, n: 'desktop' }, { width: 390, height: 844, n: 'mobile' }]) {
    const ctx = await browser.newContext({ viewport: { width: vp.width, height: vp.height } });
    const page = await ctx.newPage();
    if (USER) {
      await page.goto(BASE + '/accounts/login/', { waitUntil: 'domcontentloaded' });
      await page.fill('input[name=username]', USER);
      await page.fill('input[name=password]', PASS);
      await Promise.all([page.waitForNavigation(), page.click('button[type=submit]')]);
    }
    await page.goto(BASE + '/archive/archives/' + PK + '/', { waitUntil: 'networkidle' });
    const info = await page.evaluate(() => {
      const out = { cards: [] };
      document.querySelectorAll('.card').forEach((card) => {
        const h = card.querySelector('.card-header h5');
        if (!h) return;
        const title = h.textContent.trim();
        if (!/借阅记录|操作历史/.test(title)) return;
        const rows = Array.from(card.querySelectorAll('tbody tr')).map((tr) => {
          const r = tr.getBoundingClientRect();
          const cs = getComputedStyle(tr);
          const td = tr.querySelector('td');
          const tcs = td ? getComputedStyle(td) : null;
          return {
            text: tr.innerText.replace(/\s+/g, ' ').trim().slice(0, 60),
            h: Math.round(r.height),
            w: Math.round(r.width),
            display: cs.display,
            visibility: cs.visibility,
            opacity: cs.opacity,
            tdDisplay: tcs && tcs.display,
            tdColor: tcs && tcs.color,
            tdFontSize: tcs && tcs.fontSize,
            overflow: cs.overflow,
          };
        });
        const cr = card.getBoundingClientRect();
        const th = card.querySelector('thead th');
        const thR = th ? th.getBoundingClientRect() : null;
        const thd = card.querySelector('thead');
        const thdR = thd ? thd.getBoundingClientRect() : null;
        const tb = card.querySelector('tbody');
        const tbR = tb ? tb.getBoundingClientRect() : null;
        out.cards.push({
          title,
          cardH: Math.round(cr.height),
          cardW: Math.round(cr.width),
          thDisp: thR && thdR ? Math.round(thR.top - thdR.top) : null,
          thTop: thR ? Math.round(thR.top) : null,
          tbodyTop: tbR ? Math.round(tbR.top) : null,
          tbodyH: tbR ? Math.round(tbR.height) : null,
          thPos: th ? getComputedStyle(th).position : null,
          thTopCss: th ? getComputedStyle(th).top : null,
          stickyClass: card.querySelector('table') ? card.querySelector('table').className : null,
          rows,
        });
      });
      const tables = Array.from(document.querySelectorAll('table')).map((t) => {
        const r = t.getBoundingClientRect();
        return { cls: t.className, w: Math.round(r.width), h: Math.round(r.height), thead: !!t.tHead, rows: t.tBodies[0] ? t.tBodies[0].rows.length : 0 };
      });
      out.tables = tables;
      out.html = { borrow: document.body.innerHTML.includes('借阅记录'), chen: document.body.innerText.includes('陈映') };
      return out;
    });
    console.log('=== ' + vp.n + ' ' + vp.width + 'x' + vp.height);
    console.log(JSON.stringify(info, null, 2));
    await page.screenshot({ path: path.join(OUT, vp.n + '.png'), fullPage: true });
    await ctx.close();
  }
  await browser.close();
})();
