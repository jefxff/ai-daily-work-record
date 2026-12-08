/* ============================================================================
   每日记录三视图：列表 / 看板 / 日历
   ----------------------------------------------------------------------------
   数据来源：看板与日历要的是「筛选后的全部记录」，列表只服务端渲染当前页
   （默认 10 条），用当前页的行去凑，会把「进行中 9 条」显示成 0。所以首次切到
   看板/日历前先向 daily_record_board_data 取一次全量 JSON（只取一次，筛选参数
   与当前 URL 一致），失败才退回用本页表格行——宁可少几条，也不要空着不渲染。

   布局层面仍然是「首屏一次服务端渲染 + 客户端切换」：
   - 切视图不发请求、不改 URL，刷新一定回到列表；
   - 列宽、列序怎么改都不影响看板与日历，因为读的是数据字段不是单元格。

   看板列固定为五态（与 daily_status.py 同序）；日历按记录日期落格，今天高亮。

   两个视图都是「先铺一屏、其余就地展开」，没有分页：看板每列 20 张卡、日历每天
   3 条，超出的收成「展开剩余 N 条 / +N 条」，点开后在本列/本格内滚动，不弹层、
   不跳页——卡片和网格没有「页」，翻页只会让人以为数据被截断。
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

    // 日历底部汇总行的状态：加载中 / 全量条数 / 被截断说明。
    // 放在模块级是因为 renderCalendar 与请求回调都要读它。
    var summaryState = { loading: false, truncated: false, total: 0, shown: 0 };

    function summaryTail() {
        if (summaryState.loading) return '（正在汇总全部记录…）';
        if (summaryState.truncated) {
            return '（共 ' + summaryState.total + ' 条，仅显示最近 ' + summaryState.shown + ' 条）';
        }
        return '';
    }

    // ---------------- 看板 ----------------
    // 每列默认铺 20 张卡，其余折起来：看板是「扫一眼当前局面」的地方，
    // 一列几十张就把五列拉成一面墙，翻两屏还看不到底。要全量再点展开，
    // 展开后列体限高并内部滚动，避免某列独占整页高度把其他列甩到屏幕外。
    var BOARD_COL_LIMIT = 20;
    var expandedCols = {};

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

            var open = !!expandedCols[status];
            var body = el('div', 'dr-board__body');
            if (open) body.classList.add('is-expanded');
            if (!mine.length) {
                body.appendChild(el('p', 'dr-board__empty', '暂无'));
            }
            (open ? mine : mine.slice(0, BOARD_COL_LIMIT)).forEach(function (item) {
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

            if (mine.length > BOARD_COL_LIMIT) {
                var more = el('button', 'dr-board__more',
                    open ? '收起' : '展开剩余 ' + (mine.length - BOARD_COL_LIMIT) + ' 条');
                more.type = 'button';
                more.dataset.boardMore = status;
                more.setAttribute('aria-expanded', open ? 'true' : 'false');
                col.appendChild(more);
            }

            grid.appendChild(col);
        });

        host.appendChild(grid);
    }

    // ---------------- 日历 ----------------
    function monthKey(iso) { return iso ? iso.slice(0, 7) : ''; }

    // 一天最多铺三条：取全量后单日十几条的格子会撑得很高，
    // 把整月挤到刷屏，扫读反而更慢。多出来的收成一行「+N 条」，
    // 点开后在本格内滚动——不弹层、不跳页，月份网格的行高仍然是稳定的。
    var CAL_MAX_CHIPS = 3;
    var expandedDays = {};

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

            var dayList = byDate[iso] || [];
            var open = !!expandedDays[iso];
            if (dayList.length) {
                var chips = el('div', 'dr-cal__chips');
                if (open) chips.classList.add('is-expanded');
                (open ? dayList : dayList.slice(0, CAL_MAX_CHIPS)).forEach(function (item) {
                    var chip = el('a', 'dr-cal__chip dr-cal__chip--' + item.tone);
                    chip.href = item.href;
                    chip.title = (item.status + ' · ' + item.department + '\n' + item.content);
                    chip.appendChild(el('span', 'dr-cal__chip-time', item.time));
                    chip.appendChild(el('span', 'dr-cal__chip-text', item.content || '（无内容）'));
                    chips.appendChild(chip);
                });
                cell.appendChild(chips);
            }
            if (dayList.length > CAL_MAX_CHIPS) {
                var rest = dayList.slice(CAL_MAX_CHIPS);
                var more = el('button', 'dr-cal__more', open ? '收起' : '+' + rest.length + ' 条');
                more.type = 'button';
                more.dataset.calMore = iso;
                more.setAttribute('aria-expanded', open ? 'true' : 'false');
                if (!open) {
                    // 收起时把余下条目列进 title：不点开也能先扫一眼都是什么事
                    more.title = rest.map(function (r) {
                        return r.status + ' · ' + r.time + ' ' + r.content;
                    }).join('\n');
                }
                cell.appendChild(more);
            }

            grid.appendChild(cell);
        }
        host.appendChild(grid);

        var empty = rows.filter(function (r) { return monthKey(r.date) === month; }).length;
        host.appendChild(el('p', 'dr-cal__summary',
            month.replace('-', ' 年 ') + ' 月共 ' + empty + ' 条记录' + summaryTail()));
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

        var apiHost = document.querySelector('[data-view-api]');
        var apiUrl = apiHost ? apiHost.getAttribute('data-view-api') : '';

        // 分页条：优先认模板给的包裹元素；老模板没有包裹时退回直接找 .pagination-info，
        // 这样 JS 先上线、模板后部署也不会出现「看板底下还挂着分页」。
        var pagers = document.querySelectorAll('[data-pager-wrap], .pagination-info');

        // 兜底数据：本页表格行。全量接口失败时至少还能按当前页画出看板。
        var rows = readRows();
        var loadState = 'idle';          // idle | loading | ready | failed
        var current = 'list';
        summaryState.total = rows.length;
        summaryState.shown = rows.length;

        // 默认停在记录最多的那个月：按最新一条的月份打开，
        // 常常只是月初补录的一两条，其余记录全落在上个月里，一进来就是空日历。
        function pickMonth(list) {
            var monthCount = {};
            list.forEach(function (r) {
                var mk = monthKey(r.date);
                if (mk) monthCount[mk] = (monthCount[mk] || 0) + 1;
            });
            var best = '';
            Object.keys(monthCount).sort().reverse().forEach(function (mk) {
                if (!best || monthCount[mk] > monthCount[best]) best = mk;
            });
            if (best) return best;
            var now = new Date();
            return now.getFullYear() + '-' + (now.getMonth() + 1 < 10 ? '0' : '') + (now.getMonth() + 1);
        }

        var month = pickMonth(rows);
        var today = new Date();
        calendar.dataset.today = today.getFullYear() + '-' + (today.getMonth() + 1 < 10 ? '0' : '')
            + (today.getMonth() + 1) + '-' + (today.getDate() < 10 ? '0' : '') + today.getDate();

        function paint() {
            if (current === 'board') renderBoard(board, rows);
            if (current === 'calendar') renderCalendar(calendar, rows, month);
        }

        function loadAll() {
            if (loadState !== 'idle' || !apiUrl) return;
            loadState = 'loading';
            summaryState.loading = true;
            paint();
            fetch(apiUrl + (window.location.search || ''), {
                headers: { 'X-Requested-With': 'XMLHttpRequest' },
                credentials: 'same-origin'
            })
                .then(function (resp) { return resp.ok ? resp.json() : Promise.reject(new Error('http')); })
                .then(function (data) {
                    if (!data || !data.ok || !Array.isArray(data.items)) throw new Error('payload');
                    rows = data.items;
                    summaryState.total = typeof data.total === 'number' ? data.total : rows.length;
                    summaryState.truncated = !!data.truncated;
                    summaryState.shown = rows.length;
                    loadState = 'ready';
                    month = pickMonth(rows);
                })
                .catch(function () { loadState = 'failed'; })
                .then(function () { summaryState.loading = false; paint(); });
        }

        function show(view) {
            current = view;
            tabList.forEach(function (t) {
                var on = t.dataset.view === view;
                t.classList.toggle('is-active', on);
                t.setAttribute('aria-selected', on ? 'true' : 'false');
            });
            document.querySelectorAll('[data-view-pane]').forEach(function (pane) {
                pane.hidden = pane.dataset.viewPane !== view;
            });
            // 看板与日历是卡片 / 网格，没有「页」的概念：分页条只在列表视图出现，
            // 留着它既点了没反应（卡片不随 page 变化），又会暗示内容被截断。
            pagers.forEach(function (p) { p.hidden = view !== 'list'; });
            if (note) note.hidden = view === 'list';
            if (view === 'list') return;
            loadAll();      // 只在第一次切出去时取一次，之后走内存
            paint();
        }

        tabList.forEach(function (tab) {
            tab.addEventListener('click', function () { show(tab.dataset.view); });
        });

        board.addEventListener('click', function (e) {
            var more = e.target.closest('[data-board-more]');
            if (!more) return;
            var status = more.dataset.boardMore;
            expandedCols[status] = !expandedCols[status];
            renderBoard(board, rows);
        });

        calendar.addEventListener('click', function (e) {
            var more = e.target.closest('[data-cal-more]');
            if (more) {
                var iso = more.dataset.calMore;
                expandedDays[iso] = !expandedDays[iso];
                renderCalendar(calendar, rows, month);
                return;
            }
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
