/**
 * 深色主题全站适配巡检
 *
 * 判定口径（逐元素，只统计承载文字的节点）：
 *  1) 对比度：把祖先链上的背景色按 alpha 合成到页面底色之上，再与文字色算 WCAG 对比度。
 *     正文 < 4.5:1、大字/粗体 < 3:1 记为问题。
 *  2) 浅色板块：深色主题下仍出现面积较大、亮度很高的纯色背景（卡片/表头/输入框/弹层），
 *     说明该处写死了浅色值而没有走令牌，单独列为“浅底残留”。
 *  3) 图标/边框不可见：svg/path 的 stroke 或 border 与背景对比度 < 1.6:1 时提示。
 *
 * 用法：SESSION=<sessionid> node dark-all-pages.js [--light]
 *   加 --light 时切浅色主题做回归，用于确认修复没有把浅色改坏。
 */
const { firefox } = require('@playwright/test');
const fs = require('fs');
const path = require('path');

const BASE = 'http://127.0.0.1:18081';
const SESSION = process.env.SESSION;
const MODE = process.argv.includes('--light') ? 'light' : 'dark';
const SHOT = 'C:/Users/admin/Documents/trae_projects/ai-daily-work-record-0924/ai-daily-work-record-0525/.shot/dark-all/';

const PAGES = [
  ['工作台', '/dashboard/'],
  ['工作空间', '/workspace/'],
  ['全局搜索', '/search/?q=' + encodeURIComponent('测试')],
  ['每日记录-列表', '/daily_record/'],
  ['每日记录-新增', '/daily_record/add/'],
  ['每日记录-详情', '/daily_record/detail/325/'],
  ['每日记录-编辑', '/daily_record/edit/325/'],
  ['每日记录-周报', '/daily_record/weekly_report/'],
  ['每日记录-未完成', '/daily_record/incomplete/'],
  ['投诉-列表', '/complaint/'],
  ['投诉-新增', '/complaint/add/'],
  ['客诉-列表', '/customer_complaint/'],
  ['客诉-新增', '/customer_complaint/add/'],
  ['客户信用-列表', '/customer_credit/'],
  ['客户信用-新增', '/customer_credit/add/'],
  ['客户台账-列表', '/customer_ledger/'],
  ['客户台账-新增', '/customer_ledger/add/'],
  ['比价-列表', '/price_evaluation/'],
  ['比价-新增', '/price_evaluation/add/'],
  ['制度-列表', '/regulation/'],
  ['制度-新增', '/regulation/add/'],
  ['装修-列表', '/decoration/'],
  ['装修-新增', '/decoration/add/'],
  ['保险-列表', '/insurance/'],
  ['保险-新增', '/insurance/add/'],
  ['保险-续保', '/insurance/renew/'],
  ['保险-标的信息', '/insurance/subjects/'],
  ['到期日历', '/expiry/calendar/'],
  ['数据下载', '/data_download/'],
  ['操作日志', '/operation_log/'],
  ['操作日志-异常', '/operation_log/anomalies/'],
  ['用户管理', '/accounts/users/'],
  ['用户-新增', '/accounts/users/new/'],
  ['角色管理', '/accounts/roles/'],
  ['角色-新增', '/accounts/roles/new/'],
  ['登录会话', '/accounts/sessions/'],
  ['登录日志', '/accounts/login-logs/'],
  ['修改密码', '/accounts/password/'],
  ['API令牌', '/accounts/api-token/'],
  ['档案-首页', '/archive/'],
  ['档案-新增', '/archive/archives/new/'],
  ['档案-借阅', '/archive/borrows/'],
  ['档案-柜位', '/archive/cabinets/'],
  ['档案-分类', '/archive/categories/'],
  ['证照-列表', '/archive/licenses/'],
  ['证照-借出', '/archive/licenses/borrows/'],
  ['样品-首页', '/samples/'],
  ['样品-合作方', '/samples/partners/'],
  ['样品-样品', '/samples/samples/'],
  ['知识库-首页', '/knowledge/'],
  ['知识库-分类', '/knowledge/categories/'],
  ['通知-列表', '/notifications/'],
  ['通知-偏好', '/notifications/preferences/'],
  ['通知-发布', '/notifications/announce/'],
  ['系统-健康', '/system/health/'],
  ['系统-日志', '/system/logs/'],
  ['系统-任务', '/system/tasks/'],
  ['系统-性能', '/system/perf/'],
  ['系统-AI配置', '/system/ai-config/'],
  ['系统-备份', '/system/backup/'],
  ['Copilot-会话', '/copilot/conversations/'],
  ['Copilot-出网', '/copilot/egress/'],
  ['Copilot-质量', '/copilot/quality/'],
];


// 详情 / 编辑类页面：结构比列表页复杂（信息带、侧栏、附件、时间线），
// 用真实对象 ID，覆盖「一个有数据的页面」而不是空壳。ID 取自开发库现有数据。
const DETAIL_PAGES = [
  ['诉讼-详情', '/complaint/detail/31/'],
  ['诉讼-编辑', '/complaint/edit/31/'],
  ['客诉-编辑', '/customer_complaint/edit/167/'],
  ['客户账期-详情', '/customer_credit/detail/136/'],
  ['客户账期-编辑', '/customer_credit/edit/136/'],
  ['客户台账-详情', '/customer_ledger/detail/1163/'],
  ['客户台账-编辑', '/customer_ledger/edit/1163/'],
  ['客户评审-详情', '/customer_review/detail/34/'],
  ['档案-详情', '/archive/archives/23188/'],
  ['档案-编辑', '/archive/archives/23188/edit/'],
  ['证照-详情', '/archive/licenses/117/'],
  ['证照-编辑', '/archive/licenses/117/edit/'],
  ['台账-详情', '/archive/ledgers/55/'],
  ['柜位-编辑', '/archive/cabinets/1/edit/'],
  ['分类-编辑', '/archive/categories/17/edit/'],
  ['用户-编辑', '/accounts/users/1/edit/'],
  ['角色-编辑', '/accounts/roles/1/edit/'],
  ['每日记录-详情2', '/daily_record/detail/331/'],
  ['装修-详情', '/decoration/detail/12/'],
  ['保险-详情', '/insurance/detail/160/'],
  ['比价-详情', '/price_evaluation/detail/2/'],
  ['制度-详情', '/regulation/detail/55/'],
  ['知识库-文档', '/knowledge/document/12/'],
  ['知识库-大纲', '/knowledge/document/12/outline/'],
  ['样品-详情', '/samples/samples/74/'],
  ['搜索结果', '/search/?q=' + encodeURIComponent('备份')],
];


// 导入 / 新建 / 报表类页面：多为表单 + 拖拽区，容易残留浅色块
const EXTRA_PAGES = [
  ['投诉-导入', '/complaint/import/'],
  ['档案-导入', '/archive/import/'],
  ['台账-导入', '/archive/ledgers/import/'],
  ['证照-导入', '/archive/licenses/import/'],
  ['样品-新增', '/samples/samples/new/'],
  ['合作方-新增', '/samples/partners/new/'],
  ['保险-标的详情', '/insurance/subjects/detail/'],
  ['保险-一次性', '/insurance/subjects/one-off/'],
  ['系统-知识报告', '/system/knowledge-report/'],
];
const SCAN = (mode) => {
  const DARK = mode === 'dark';
  const parse = (v) => {
    if (!v || v === 'transparent' || v === 'none') return null;
    const m = (v || '').match(/[\d.]+/g);
    if (!m) return null;
    let rgb = [Number(m[0]), Number(m[1]), Number(m[2])];
    // color-mix()/color(srgb...) 的计算值是 0~1 的浮点三元组，
    // 直接当 0~255 用会把白色算成近黑，误报一大片。
    if (/^color\(/.test(v)) rgb = rgb.map((x) => Math.round(x * 255));
    return rgb.concat(m.length > 3 ? Number(m[3]) : 1);
  };
  const lin = (c) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  };
  const lum = (rgb) => 0.2126 * lin(rgb[0]) + 0.7152 * lin(rgb[1]) + 0.0722 * lin(rgb[2]);
  const over = (top, bottom) => {
    const a = top[3];
    return [0, 1, 2].map((i) => Math.round(top[i] * a + bottom[i] * (1 - a))).concat(1);
  };
  const ratio = (a, b) => {
    const l1 = lum(a), l2 = lum(b);
    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
  };
  const bgOf = (el, pageBg) => {
    const chain = [];
    let n = el;
    while (n && n.nodeType === 1) {
      const c = parse(getComputedStyle(n).backgroundColor);
      if (c && c[3] > 0.02) {
        chain.push(c);
        if (c[3] >= 0.98) break;
      }
      n = n.parentElement;
    }
    let base = pageBg;
    for (let i = chain.length - 1; i >= 0; i--) base = over(chain[i], base);
    return base;
  };
  const sel = (el) => {
    let s = el.tagName.toLowerCase();
    if (el.id) return s + '#' + el.id;
    const cls = (el.className || '').toString().trim().split(/\s+/).filter(Boolean).slice(0, 3);
    if (cls.length) s += '.' + cls.join('.');
    return s;
  };

  const html = getComputedStyle(document.documentElement).backgroundColor;
  let pageBg = parse(html);
  if (!pageBg || pageBg[3] < 0.9) {
    pageBg = parse(getComputedStyle(document.body).backgroundColor) || [255, 255, 255, 1];
  }
  pageBg = over(pageBg, [255, 255, 255, 1]);

  const contrast = [];
  const lightPatch = [];
  const hiddenIcon = [];

  document.querySelectorAll('main *, .sidebar *, .topnav *, .app-topbar *').forEach((el) => {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) < 0.1) return;
    const box = el.getBoundingClientRect();
    if (box.width < 2 || box.height < 2) return;
    if (el.closest('.sr-only, .visually-hidden, .skip-link, [aria-hidden="true"]')) return;

    // 只看自己直接承载的文字
    const text = Array.from(el.childNodes)
      .filter((n) => n.nodeType === 3)
      .map((n) => n.textContent.trim())
      .join('')
      .trim();
    const bg = bgOf(el, pageBg);

    if (text) {
      const fg = parse(cs.color);
      if (fg) {
        const alpha = fg[3] >= 1 ? 1 : fg[3];
        const fgSolid = alpha < 1 ? over([fg[0], fg[1], fg[2], alpha], bg) : fg;
        const r = ratio(fgSolid, bg);
        const size = parseFloat(cs.fontSize);
        const bold = Number(cs.fontWeight) >= 600;
        const large = size >= 24 || (size >= 18.66 && bold);
        const need = large ? 3 : 4.5;
        // 文本透明（aria 语义或纯装饰）不计
        if (r < need) {
          contrast.push({
            el: sel(el), text: text.slice(0, 26), r: Math.round(r * 100) / 100,
            need, fg: cs.color, bg: 'rgb(' + bg.slice(0, 3).join(', ') + ')',
          });
        }
      }
    }

    // 浅底残留：只对深色主题有意义（浅色主题下白卡片是正常的）
    const own = parse(cs.backgroundColor);
    if (DARK && own && own[3] > 0.8 && lum(own) > 0.62) {
      const area = box.width * box.height;
      if (area > 4000 && !el.closest('.modal, .confirm-modal, .dropdown-menu')) {
        lightPatch.push({ el: sel(el), w: Math.round(box.width), h: Math.round(box.height), bg: cs.backgroundColor });
      }
    }

    // 图标线条是否可见
    if (el.tagName.toLowerCase() === 'svg' || el.tagName.toLowerCase() === 'path') {
      const stroke = parse(getComputedStyle(el).stroke);
      const iconFg = stroke && stroke[3] > 0.1 ? stroke : parse(cs.color);
      if (iconFg) {
        const rr = ratio(over([iconFg[0], iconFg[1], iconFg[2], iconFg[3] || 1], bg), bg);
        if (rr < 1.6) hiddenIcon.push({ el: sel(el), r: Math.round(rr * 100) / 100, stroke: getComputedStyle(el).stroke });
      }
    }
  });

  return {
    url: location.pathname + location.search,
    title: (document.title || '').slice(0, 30),
    theme: document.documentElement.getAttribute('data-theme'),
    pageBg: 'rgb(' + pageBg.slice(0, 3).join(', ') + ')',
    contrast, lightPatch, hiddenIcon,
  };
};

(async () => {
  fs.mkdirSync(SHOT, { recursive: true });
  const browser = await firefox.launch();
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  await ctx.addCookies([{ name: 'sessionid', value: SESSION, domain: '127.0.0.1', path: '/' }]);
  // 主题由 base.js 在 <head> 同步读取 localStorage 的 adw-theme，
  // 必须在任何脚本执行前写入，否则量到的仍是浅色底。
  await ctx.addInitScript((m) => {
    try { localStorage.setItem('adw-theme', m); } catch (e) {}
  }, MODE);
  const page = await ctx.newPage();
  const errors = [];
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text().slice(0, 120)); });

  const report = [];
  for (const [name, url] of (process.argv.includes('--detail') ? DETAIL_PAGES : process.argv.includes('--extra') ? EXTRA_PAGES : PAGES)) {
    let res;
    try {
      await page.goto(BASE + url, { waitUntil: 'domcontentloaded', timeout: 25000 });
      await page.waitForTimeout(280);
      res = await page.evaluate(SCAN, MODE);
    } catch (e) {
      report.push({ name, url, error: String(e).slice(0, 90) });
      continue;
    }
    res.name = name;
    const bad = res.contrast.length + res.lightPatch.length + res.hiddenIcon.length;
    console.log(
      (bad ? 'FAIL ' : 'ok   ') + name.padEnd(14, ' ') + ' 对比' + String(res.contrast.length).padStart(2) +
      '  浅底' + String(res.lightPatch.length).padStart(2) + '  图标' + String(res.hiddenIcon.length).padStart(2) +
      '  bg=' + res.pageBg
    );
    report.push(res);
    if (bad) {
      await page.screenshot({ path: SHOT + MODE + '-' + name.replace(/[^\w\u4e00-\u9fa5]+/g, '_') + '.png', fullPage: true });
    }
  }

  fs.writeFileSync(SHOT + 'report-' + MODE + '.json', JSON.stringify({ mode: MODE, report, errors }, null, 1));
  const total = report.reduce((a, r) => a + (r.contrast ? r.contrast.length : 0), 0);
  const pages = report.filter((r) => r.contrast && (r.contrast.length || r.lightPatch.length || r.hiddenIcon.length)).length;
  console.log('\n=== ' + MODE + ' 合计：' + report.length + ' 页，问题页 ' + pages + ' 个，对比度问题 ' + total + ' 处，console 错误 ' + errors.length + ' 条');
  await browser.close();
})();
