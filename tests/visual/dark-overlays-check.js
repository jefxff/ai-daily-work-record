/**
 * 深色主题浮层巡检：弹层 / 下拉 / 抽屉 / 提示条 / 面板
 *
 * 列表页正文由 dark-all-pages.js 覆盖，这里专查「点开才出现」的界面：
 * 筛选下拉、表格列设置、用户菜单、通知菜单、确认弹窗、toast、AI 面板、看板快捷面板。
 * 判定口径与主脚本一致（合成祖先背景后算 WCAG 对比度），但扫描范围收窄到浮层容器，
 * 避免把页面正文的问题重复计一遍。
 *
 * 用法：SESSION=<id> node dark-overlays-check.js
 */
const { firefox } = require('@playwright/test');
const fs = require('fs');

const BASE = 'http://127.0.0.1:18081';
const SESSION = process.env.SESSION;
const SHOT = 'C:/Users/admin/Documents/trae_projects/ai-daily-work-record-0924/ai-daily-work-record-0525/.shot/dark-overlay/';

const SCAN_SCOPE = (sel) => {
  const parse = (v) => {
    if (!v || v === 'transparent' || v === 'none') return null;
    const m = (v || '').match(/[\d.]+/g);
    if (!m) return null;
    let rgb = [Number(m[0]), Number(m[1]), Number(m[2])];
    if (/^color\(/.test(v)) rgb = rgb.map((x) => Math.round(x * 255));
    return rgb.concat(m.length > 3 ? Number(m[3]) : 1);
  };
  const lin = (c) => { const s = c / 255; return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4); };
  const lum = (rgb) => 0.2126 * lin(rgb[0]) + 0.7152 * lin(rgb[1]) + 0.0722 * lin(rgb[2]);
  const over = (top, bottom) => {
    const a = top[3];
    return [0, 1, 2].map((i) => Math.round(top[i] * a + bottom[i] * (1 - a))).concat(1);
  };
  const ratio = (a, b) => {
    const l1 = lum(a), l2 = lum(b);
    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
  };

  const root = document.querySelector(sel);
  if (!root) return { missing: true, items: [] };

  const htmlBg = parse(getComputedStyle(document.documentElement).backgroundColor);
  let pageBg = htmlBg && htmlBg[3] > 0.9 ? htmlBg : (parse(getComputedStyle(document.body).backgroundColor) || [255, 255, 255, 1]);
  pageBg = over(pageBg, [255, 255, 255, 1]);

  const bgOf = (el) => {
    const chain = [];
    let n = el;
    while (n && n.nodeType === 1) {
      const c = parse(getComputedStyle(n).backgroundColor);
      if (c && c[3] > 0.02) { chain.push(c); if (c[3] >= 0.98) break; }
      n = n.parentElement;
    }
    let base = pageBg;
    for (let i = chain.length - 1; i >= 0; i--) base = over(chain[i], base);
    return base;
  };
  const label = (el) => {
    let s = el.tagName.toLowerCase();
    if (el.id) return s + '#' + el.id;
    const cls = (el.className || '').toString().trim().split(/\s+/).filter(Boolean).slice(0, 3);
    return cls.length ? s + '.' + cls.join('.') : s;
  };

  const items = [];
  root.querySelectorAll('*').forEach((el) => {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) < 0.1) return;
    if (el.closest('.sr-only, .visually-hidden, [aria-hidden="true"]')) return;
    const text = Array.from(el.childNodes).filter((n) => n.nodeType === 3).map((n) => n.textContent.trim()).join('').trim();
    if (!text) return;
    const bg = bgOf(el);
    const fg = parse(cs.color);
    if (!fg) return;
    const solid = fg[3] < 1 ? over([fg[0], fg[1], fg[2], fg[3]], bg) : fg;
    const r = ratio(solid, bg);
    const size = parseFloat(cs.fontSize);
    const bold = Number(cs.fontWeight) >= 600;
    const need = (size >= 24 || (size >= 18.66 && bold)) ? 3 : 4.5;
    if (r < need) items.push({ el: label(el), text: text.slice(0, 20), r: Math.round(r * 100) / 100, need, fg: cs.color, bg: 'rgb(' + bg.slice(0, 3).join(', ') + ')' });
  });

  const rootCs = getComputedStyle(root);
  return {
    missing: false,
    panelBg: rootCs.backgroundColor,
    panelColor: rootCs.color,
    items,
  };
};

const CASES = [
  {
    name: '筛选下拉',
    url: '/daily_record/',
    sel: '.filter-dropdown',
    open: async (p) => {
      const btn = p.locator('.filter-container .filter-toggle, #filterBtn').first();
      await btn.click();
      await p.waitForTimeout(220);
    },
  },
  {
    name: '列设置面板',
    url: '/daily_record/',
    sel: '.col-settings-panel',
    open: async (p) => {
      await p.locator('.col-settings-toggle, .table-tools-bar button').first().click();
      await p.waitForTimeout(220);
    },
  },
  {
    name: '用户菜单',
    url: '/daily_record/',
    sel: '#navUserMenu',
    open: async (p) => {
      await p.locator('#navUserArea').first().click();
      await p.waitForTimeout(220);
    },
  },
  {
    name: '通知菜单',
    url: '/daily_record/',
    sel: '#navNotifyMenu',
    open: async (p) => {
      await p.locator('#navBellBtn').first().click();
      await p.waitForTimeout(400);
    },
  },
  {
    name: '确认弹窗',
    url: '/daily_record/',
    sel: '#confirmBackdrop',
    open: async (p) => {
      await p.evaluate(() => {
        const b = document.getElementById('confirmBackdrop');
        if (b) b.classList.add('show');
      });
      await p.waitForTimeout(220);
    },
  },
  {
    name: 'Toast 提示',
    url: '/daily_record/',
    sel: '.app-toast',
    open: async (p) => {
      await p.evaluate(() => {
        const c = document.getElementById('toastContainer');
        if (!c) return;
        const t = document.createElement('div');
        t.className = 'app-toast';
        t.textContent = '深色主题校验：保存成功';
        c.appendChild(t);
      });
      await p.waitForTimeout(220);
    },
  },
  {
    name: 'AI 助手面板',
    url: '/daily_record/',
    sel: '#copilotPanel',
    open: async (p) => {
      await p.evaluate(() => {
        const fab = document.getElementById('copilotFab');
        if (fab) { fab.hidden = false; fab.click(); }
      });
      await p.waitForTimeout(500);
    },
  },
  {
    name: '看板快捷面板',
    url: '/daily_record/',
    sel: '.dr-board__pop',
    open: async (p) => {
      await p.locator('.dr-view-tabs [data-view="board"]').first().click();
      await p.waitForSelector('.dr-board__grid');
      await p.locator('[data-board-act="status"]').first().click();
      await p.waitForTimeout(260);
    },
  },
];

(async () => {
  fs.mkdirSync(SHOT, { recursive: true });
  const browser = await firefox.launch();
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  await ctx.addCookies([{ name: 'sessionid', value: SESSION, domain: '127.0.0.1', path: '/' }]);
  await ctx.addInitScript(() => { try { localStorage.setItem('adw-theme', 'dark'); } catch (e) {} });
  const page = await ctx.newPage();
  const errors = [];
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text().slice(0, 100)); });

  let fail = 0;
  for (const c of CASES) {
    try {
      await page.goto(BASE + c.url, { waitUntil: 'domcontentloaded' });
      await page.waitForTimeout(280);
      await c.open(page);
      const res = await page.evaluate(SCAN_SCOPE, c.sel);
      if (res.missing) {
        console.log('SKIP ' + c.name + '  未找到容器 ' + c.sel);
        continue;
      }
      const bad = res.items.length;
      if (bad) fail++;
      console.log((bad ? 'FAIL ' : 'ok   ') + c.name.padEnd(10, ' ') + ' 对比' + String(bad).padStart(2) +
        '  底' + res.panelBg + ' 字' + res.panelColor);
      if (bad) {
        res.items.slice(0, 6).forEach((i) => console.log('        ' + i.el.slice(0, 34).padEnd(36) + i.text.padEnd(14) + i.r + '/' + i.need + '  ' + i.fg + ' on ' + i.bg));
        await page.screenshot({ path: SHOT + c.name + '.png' });
      }
    } catch (e) {
      console.log('ERROR ' + c.name + '  ' + String(e).slice(0, 90));
      fail++;
    }
  }
  console.log('\n=== 浮层 ' + CASES.length + ' 项，异常 ' + fail + ' 项，console 错误 ' + errors.length + ' 条');
  await browser.close();
})();
