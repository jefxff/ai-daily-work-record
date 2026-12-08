/* ============================================================================
   每日记录三视图：列表 / 看板 / 日历
   ----------------------------------------------------------------------------
   数据来源只有一个：服务端已经渲染好的表格行。JS 只读 <tr data-*> 重建另外
   两种视图，因此：

   - 首屏仍是一次服务端渲染，没有第二份 JSON，也不会出现「表格 10 条、看板 12 条」；
   - 筛选、排序、分页全部沿用服务端链接，切视图不改 URL——刷新一定回到列表，
     否则刷新后停在看板、URL 里又没有视图参数，刷新前后状态就对不上；
   - 列宽、列序怎么改都不影响看板与日历，因为读的是 data 属性不是在解析单元格。

   看板列固定为五态（与 daily_status.py 同序）；日历按记录日期落格，今天高亮。
   ========================================================================== */
(function () {
    'use strict';

    var STATUS_ORDER = ['未完成', '进行中', '待复核', '受阻', '完成'];
    var WEEK_LABEL = ['一', '二', '三', '四', '五', '六', '日'];

    function readRows() {
        var rows = document.querySelectorAll('.dr-table tbody tr[data-id]');
        return Array.prototype.map.call(rows, function (tr) {
            return {
                id: tr.dataset.id || '',
                href: tr.dataset.href || '',
                status: tr.dataset.status || '',
                tone: tr.dataset.tone || 'todo',
                progress: parseInt(tr.dataset.progress, 10) || 0,
                department: tr.dataset.department || '',
                content: tr.dataset.content || '',
                date: tr.dataset.date || '',
                time: tr.dataset.time || '',
                due: tr.dataset.due || '',
                dueNote: tr.dataset.dueNote === '' ? null : parseInt(tr.dataset.dueNote, 10)
            };
        });
    }

    function el(tag, cls, text) {
        var node = document.createElement(tag);
        if (cls) node.className = cls;
        if (text !== undefined) node.textContent = text;
        return node;
    }

    function dueText(item) {
        if (!item.due) return '未设截至日期';
        if (item.dueNote === null || isNaN(item.dueNote)) return '截至 ' + item.due;
        if (item.dueNote < 0) return '已逾期 ' + Math.abs(item.dueNote) + ' 天';
        if (item.dueNote === 0) return '今天到期';
        return '剩余 ' + item.dueNote + ' 天';
    }

    // ---------------- 看板 ----------------
    function renderBoard(host, rows) {
        host.innerHTML = '';
        var grid = el('div', 'dr-board__grid');

        STATUS_ORDER.forEach(function (status) {
            var mine = rows.filter(function (r) { return r.status === status; });
            var tone = mine.length ? mine[0].tone : 'todo';
            var col = el('div', 'dr-board__col dr-board__col--' + tone);

            var head = el('div', 'dr-board__head');
            head.appendChild(el('span', 'dr-board__title', status));
            head.appendChild(el('span', 'dr-board__count', String(mine.length)));
            col.appendChild(head);

            var body = el('div', 'dr-board__body');
            if (!mine.length) {
                body.appendChild(el('p', 'dr-board__empty', '暂无'));
            }
            mine.forEach(function (item) {
                var card = el('a', 'dr-board__card');
                card.href = item.href;
                card.appendChild(el('span', 'dr-board__card-dept', item.department || '—'));
                card.appendChild(el('span', 'dr-board__card-text', item.content || '（无内容）'));

                var meta = el('div', 'dr-board__meta');
                meta.appendChild(el('span', 'dr-board__meta-date', (item.date || '').slice(5) + ' ' + item.time));
                // 已完成的记录只标「已完成」：截至日期是历史事实，再标逾期会误导
                var done = item.status === '完成';
                var due = el('span', 'dr-board__meta-due', done ? '已完成' : dueText(item));
                if (!done && item.dueNote !== null && !isNaN(item.dueNote) && item.dueNote < 0) {
                    due.classList.add('is-overdue');
                }
                meta.appendChild(due);
                card.appendChild(meta);

                var bar = el('div', 'dr-board__bar');
                var fill = el('span', 'dr-board__bar-fill');
                fill.style.width = Math.max(0, Math.min(100, item.progress)) + '%';
                bar.appendChild(fill);
                var foot = el('div', 'dr-board__foot');
                foot.appendChild(bar);
                foot.appendChild(el('span', 'dr-board__pct', item.progress + '%'));
                card.appendChild(foot);

                body.appendChild(card);
            });

            col.appendChild(body);
            grid.appendChild(col);
        });

        host.appendChild(grid);
    }

    // ---------------- 日历 ----------------
    function monthKey(iso) { return iso ? iso.slice(0, 7) : ''; }

    function renderCalendar(host, rows, month) {
        host.innerHTML = '';
        var byDate = {};
        rows.forEach(function (r) {
            if (!r.date) return;
            (byDate[r.date] = byDate[r.date] || []).push(r);
        });

        var head = el('div', 'dr-cal__head');
        var prev = el('button', 'dr-cal__nav', '‹');
        prev.type = 'button';
        prev.setAttribute('aria-label', '上个月');
        prev.dataset.calNav = '-1';
        var next = el('button', 'dr-cal__nav', '›');
        next.type = 'button';
        next.setAttribute('aria-label', '下个月');
        next.dataset.calNav = '1';
        var title = el('span', 'dr-cal__title', month.replace('-', ' 年 ') + ' 月');
        head.appendChild(prev);
        head.appendChild(title);
        head.appendChild(next);
        host.appendChild(head);

        var parts = month.split('-');
        var year = parseInt(parts[0], 10);
        var mon = parseInt(parts[1], 10) - 1;
        var first = new Date(year, mon, 1);
        var startOffset = (first.getDay() + 6) % 7;   // 周一为一周起点
        var days = new Date(year, mon + 1, 0).getDate();

        var grid = el('div', 'dr-cal__grid');
        WEEK_LABEL.forEach(function (w) {
            grid.appendChild(el('div', 'dr-cal__dow', '周' + w));
        });
        for (var i = 0; i < startOffset; i++) {
            grid.appendChild(el('div', 'dr-cal__cell dr-cal__cell--blank'));
        }

        var today = host.dataset.today || '';
        for (var d = 1; d <= days; d++) {
            var iso = month + '-' + (d < 10 ? '0' + d : d);
            var cell = el('div', 'dr-cal__cell');
            if (iso === today) cell.classList.add('is-today');
            var day = el('span', 'dr-cal__day', String(d));
            cell.appendChild(day);

            (byDate[iso] || []).forEach(function (item) {
                var chip = el('a', 'dr-cal__chip dr-cal__chip--' + item.tone);
                chip.href = item.href;
                chip.title = (item.status + ' · ' + item.department + '\n' + item.content);
                chip.appendChild(el('span', 'dr-cal__chip-time', item.time));
                chip.appendChild(el('span', 'dr-cal__chip-text', item.content || '（无内容）'));
                cell.appendChild(chip);
            });

            grid.appendChild(cell);
        }
        host.appendChild(grid);

        var empty = rows.filter(function (r) { return monthKey(r.date) === month; }).length;
        host.appendChild(el('p', 'dr-cal__summary',
            month.replace('-', ' 年 ') + ' 月共 ' + empty + ' 条记录（本页）'));
    }

    // ---------------- 切换 ----------------
    function init() {
        var tabs = document.querySelectorAll('.dr-view-tabs .seg-tabs__item');
        if (!tabs.length) return;
        var tabList = Array.prototype.slice.call(tabs);
        var board = document.querySelector('[data-view-pane="board"]');
        var calendar = document.querySelector('[data-view-pane="calendar"]');
        var note = document.querySelector('[data-view-note]');
        if (!board || !calendar) return;

        var rows = readRows();
        var today = new Date();

        // 默认停在记录最多的那个月：按最新一条的月份打开，
        // 常常只是月初补录的一两条，本页其余记录全落在上个月里，一进来就是空日历。
        var monthCount = {};
        rows.forEach(function (r) {
            var mk = monthKey(r.date);
            if (mk) monthCount[mk] = (monthCount[mk] || 0) + 1;
        });
        var month = '';
        Object.keys(monthCount).sort().reverse().forEach(function (mk) {
            if (!month || monthCount[mk] > monthCount[month]) month = mk;
        });
        if (!month) {
            month = today.getFullYear() + '-' + (today.getMonth() + 1 < 10 ? '0' : '') + (today.getMonth() + 1);
        }
        calendar.dataset.today = today.getFullYear() + '-' + (today.getMonth() + 1 < 10 ? '0' : '')
            + (today.getMonth() + 1) + '-' + (today.getDate() < 10 ? '0' : '') + today.getDate();

        var rendered = { board: false, calendar: false };

        function show(view) {
            tabList.forEach(function (t) {
                var on = t.dataset.view === view;
                t.classList.toggle('is-active', on);
                t.setAttribute('aria-selected', on ? 'true' : 'false');
            });
            document.querySelectorAll('[data-view-pane]').forEach(function (pane) {
                pane.hidden = pane.dataset.viewPane !== view;
            });
            if (note) note.hidden = view === 'list';
            if (view === 'board' && !rendered.board) { renderBoard(board, rows); rendered.board = true; }
            if (view === 'calendar' && !rendered.calendar) { renderCalendar(calendar, rows, month); rendered.calendar = true; }
        }

        tabList.forEach(function (tab) {
            tab.addEventListener('click', function () { show(tab.dataset.view); });
        });

        calendar.addEventListener('click', function (e) {
            var btn = e.target.closest('[data-cal-nav]');
            if (!btn) return;
            var parts = month.split('-');
            var y = parseInt(parts[0], 10);
            var m = parseInt(parts[1], 10) - 1 + parseInt(btn.dataset.calNav, 10);
            var dt = new Date(y, m, 1);
            month = dt.getFullYear() + '-' + (dt.getMonth() + 1 < 10 ? '0' : '') + (dt.getMonth() + 1);
            renderCalendar(calendar, rows, month);
        });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
