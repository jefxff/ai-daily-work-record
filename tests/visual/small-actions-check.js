/**
 * 系统模块小屏按钮排布巡检
 *
 * 量什么：
 *  1) 文档横向溢出（scrollWidth > innerWidth）——最直观的"乱"
 *  2) 工具条容器内直接子项的几何：是否换行、同行宽度是否碎裂、是否被挤出视口
 *  3) 所有可见按钮/输入框的位置与尺寸，便于人工比对同一行是否出现"高矮胖瘦"
 *
 * 用法：SESSION=<sessionid> node small-actions-check.js
 */
const { firefox } = require('@playwright/test');
const fs = require('fs');

const BASE = 'http://127.0.0.1:8080';
const SESSION = process.env.SESSION;
const OUT = 'C:/Users/admin/Documents/trae_projects/ai-daily-work-record-0924/ai-daily-work-record-0525/.shot/small-actions/';

const PAGES = [
  ['用户管理', '/accounts/users/'],
  ['角色管理', '/accounts/roles/'],
  ['数据备份', '/system/backup/'],
  ['AI外发审计', '/copilot/egress/'],
];
const WIDTHS = [375, 414, 768, 900, 1440];

const SCAN = () => {
  const vw = window.innerWidth;
  const round = (n) => Math.round(n);
  const res = {
    vw,
    docScrollW: document.documentElement.scrollWidth,
    overflowX: document.documentElement.scrollWidth > vw + 1,
    groups: [],
    items: [],
  };

  // 工具条候选容器：页面操作条 / 审计筛选条 / 卡片头部 / 页头
  const containers = document.querySelectorAll('.page-actions, .aiq-filter, .page-header, .card-body > .d-flex, .card-body > .d-flex.justify-content-between');
  for (const c of containers) {
    const cr = c.getBoundingClientRect();
    if (cr.width < 60) continue;
    const kids = [];
    for (const k of c.children) {
      const r = k.getBoundingClientRect();
      const cs = getComputedStyle(k);
      const isFlex = cs.display.includes('flex');
      // 只记录"有可见内容的直接子项"，以及它们的首层交互子元素
      if (r.width < 2 || r.height < 2) continue;
      const inner = [...k.querySelectorAll('button, a.btn, a.btn-primary, a.btn-transparent, input:not([type=hidden]), select')]
        .slice(0, 8)
        .map((e) => {
          const er = e.getBoundingClientRect();
          return {
            t: (e.innerText || e.value || e.placeholder || e.type || '').trim().slice(0, 14),
            x: round(er.x), y: round(er.y), w: round(er.width), h: round(er.height),
            right: round(er.right),
            out: er.right > vw + 1 || er.x < -1,
          };
        });
      kids.push({
        cls: (k.className || '').toString().slice(0, 46),
        flex: isFlex,
        x: round(r.x), y: round(r.y), w: round(r.width), h: round(r.height),
        right: round(r.right),
        out: r.right > vw + 1 || r.x < -1,
        inner,
      });
    }
    if (kids.length) {
      res.groups.push({
        sel: (c.className || '').toString().slice(0, 56),
        x: round(cr.x), y: round(cr.y), w: round(cr.width), h: round(cr.height), right: round(cr.right),
        out: cr.right > vw + 1,
        kids,
      });
    }
  }

  // 全页可见交互元素
  const nodes = document.querySelectorAll('button, a.btn, a.btn-primary, a.btn-transparent, input:not([type=hidden]), select');
  for (const el of nodes) {
    if (el.offsetParent === null) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) continue;
    if (r.bottom < 0 || r.top > window.innerHeight * 3) continue;
    res.items.push({
      tag: el.tagName.toLowerCase(),
      cls: (el.className || '').toString().slice(0, 40),
      t: (el.innerText || el.value || el.placeholder || '').trim().slice(0, 16),
      x: round(r.x), y: round(r.y), w: round(r.width), h: round(r.height),
      out: r.right > vw + 1 || r.x < -1,
    });
  }
  return res;
};

(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  const browser = await firefox.launch();
  const summary = [];

  for (const w of WIDTHS) {
    const ctx = await browser.newContext({ viewport: { width: w, height: 900 } });
    await ctx.addCookies([{ name: 'sessionid', value: SESSION, domain: '127.0.0.1', path: '/' }]);
    const page = await ctx.newPage();

    for (const [name, url] of PAGES) {
      const rec = { width: w, name, url };
      try {
        await page.goto(BASE + url, { waitUntil: 'domcontentloaded', timeout: 25000 });
        await page.waitForTimeout(320);
        rec.data = await page.evaluate(SCAN);
        const tag = `${w}-${name}`;
        await page.screenshot({ path: OUT + tag + '.png', fullPage: true });
      } catch (e) {
        rec.error = String(e).slice(0, 120);
      }
      const d = rec.data;
      const outItems = d ? d.items.filter((i) => i.out) : [];
      console.log(
        `${String(w).padStart(4)} | ${name.padEnd(8, ' ')} | 横向溢出 ${d ? (d.overflowX ? 'YES' : 'no ') : 'ERR'} ` +
        `scrollW=${d ? d.docScrollW : '-'} | 出界元素 ${outItems.length}`
      );
      if (outItems.length) {
        for (const i of outItems.slice(0, 6)) console.log(`        × ${i.tag} "${i.t}" x=${i.x} w=${i.w} right=${i.x + i.w}`);
      }
      if (d && d.groups.length) {
        for (const g of d.groups) {
          const rows = [...new Set(g.kids.map((k) => k.y))].length;
          console.log(`        容器[${g.sel}] w=${g.w} 子项${g.kids.length} 行数${rows}`);
        }
      }
      summary.push(rec);
    }
    await ctx.close();
  }

  fs.writeFileSync(OUT + 'report.json', JSON.stringify(summary, null, 1));
  await browser.close();
  console.log('\n截图与明细：' + OUT);
})();
