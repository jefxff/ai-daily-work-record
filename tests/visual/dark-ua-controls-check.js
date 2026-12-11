/**
 * 深色主题「浏览器默认控件底」探针
 *
 * 项目没有全局 button/input 重置，凡是只靠类名排版、没有显式声明 background 的
 * <button>/<input>/<select>，深色主题下都会露出 UA 的浅灰底（#e9e9ed 一类）。
 * 这类问题面积小、不会被「大块浅底」规则抓到，也不一定伴随对比度失败，单独查。
 */
const { firefox } = require('@playwright/test');

const BASE = 'http://127.0.0.1:18081';
const SESSION = process.env.SESSION;

const PAGES = [
  '/dashboard/', '/workspace/', '/daily_record/', '/daily_record/add/', '/daily_record/detail/325/',
  '/complaint/', '/complaint/add/', '/customer_complaint/', '/customer_credit/', '/customer_credit/add/',
  '/customer_ledger/', '/price_evaluation/', '/regulation/', '/decoration/', '/insurance/',
  '/insurance/subjects/', '/expiry/calendar/', '/operation_log/', '/accounts/users/', '/accounts/roles/',
  '/accounts/sessions/', '/accounts/password/', '/archive/', '/archive/archives/new/', '/archive/borrows/',
  '/archive/cabinets/', '/archive/licenses/', '/samples/', '/samples/partners/', '/samples/samples/',
  '/knowledge/', '/knowledge/categories/', '/notifications/', '/notifications/preferences/', '/system/logs/',
  '/system/tasks/', '/system/health/', '/system/backup/', '/system/ai-config/', '/copilot/egress/',
];

const PROBE = () => {
  const parse = (v) => {
    const m = (v || '').match(/[\d.]+/g);
    if (!m) return null;
    let rgb = [Number(m[0]), Number(m[1]), Number(m[2])];
    if (/^color\(/.test(v)) rgb = rgb.map((x) => Math.round(x * 255));
    return rgb.concat(m.length > 3 ? Number(m[3]) : 1);
  };
  const lin = (c) => { const s = c / 255; return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4); };
  const lum = (rgb) => 0.2126 * lin(rgb[0]) + 0.7152 * lin(rgb[1]) + 0.0722 * lin(rgb[2]);
  const out = [];
  document.querySelectorAll('button, input, select, textarea, progress').forEach((el) => {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden') return;
    if (el.type === 'checkbox' || el.type === 'radio' || el.type === 'range' || el.type === 'file') return;
    const box = el.getBoundingClientRect();
    if (box.width * box.height < 150) return;
    const bg = parse(cs.backgroundColor);
    if (!bg || bg[3] < 0.5) return;
    if (lum(bg) < 0.85) return;                        // 只看接近白/浅灰的底
    if (el.classList.contains('btn') || el.classList.contains('form-control') ||
        el.classList.contains('form-select') || el.classList.contains('badge')) return;
    out.push({
      el: el.tagName.toLowerCase() + (el.id ? '#' + el.id : '.' + (el.className || '').toString().trim().split(/\s+/).slice(0, 2).join('.')),
      w: Math.round(box.width), h: Math.round(box.height), bg: cs.backgroundColor,
      text: (el.value || el.textContent || '').trim().slice(0, 14),
    });
  });
  return out;
};

(async () => {
  const browser = await firefox.launch();
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  await ctx.addCookies([{ name: 'sessionid', value: SESSION, domain: '127.0.0.1', path: '/' }]);
  await ctx.addInitScript(() => { try { localStorage.setItem('adw-theme', 'dark'); } catch (e) {} });
  const page = await ctx.newPage();

  const agg = new Map();
  for (const url of PAGES) {
    try {
      await page.goto(BASE + url, { waitUntil: 'domcontentloaded', timeout: 20000 });
      await page.waitForTimeout(220);
      const hits = await page.evaluate(PROBE);
      hits.forEach((h) => {
        const k = h.el;
        if (!agg.has(k)) agg.set(k, { ...h, pages: [] });
        agg.get(k).pages.push(url);
      });
    } catch (e) { /* 跳过 */ }
  }
  if (!agg.size) console.log('未发现 UA 默认浅底控件');
  [...agg.values()].sort((a, b) => b.pages.length - a.pages.length).forEach((h) => {
    console.log(String(h.pages.length).padStart(3) + ' 页  ' + h.el.slice(0, 44).padEnd(46) + h.w + 'x' + h.h + '  bg=' + h.bg + '  「' + h.text + '」');
  });
  await browser.close();
})();
