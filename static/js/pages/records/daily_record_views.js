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

   看板：默认只铺「未完成 / 进行中 / 受阻」三列，完成列收进顶部按钮——
   完成的记录是历史，天天占 1/4 屏宽却几乎不看；要回顾时点「显示已完成」再展开。
   卡片右上角各给三个图标按钮（状态与进度 / 加子任务 / 写跟进），与左上角部门同一基线，
   点开在卡片内展开一小块面板，提交走 JSON 接口后就地重画，不跳详情页。
   完成列只读：完成态在详情页与接口层都已锁定，这里也不再给写入入口。

   两个视图都是「先铺一屏、其余就地展开」，没有分页：看板每列 20 张卡、日历每天
   3 条，超出的收成「展开剩余 N 条 / +N 条」，点开后在本列/本格内滚动，不弹层、
   不跳页——卡片和网格没有「页」，翻页只会让人以为数据被截断。
   ========================================================================== */
(function () {
    'use strict';

    var STATUS_ORDER = ['未完成', '进行中', '受阻', '完成'];
    var STATUS_TONE = {'未完成': 'todo', '进行中': 'doing', '受阻': 'blocked', '完成': 'done'};
    var STATUS_DONE = '完成';
    var WEEK_LABEL = ['一', '二', '三', '四', '五', '六', '日'];

    function readRows() {
        var rows = document.querySelectorAll('.dr-table tbody tr[data-id]');
        return Array.prototype.map.call(rows, function (tr) {
            return {
                id: tr.dataset.id || '',
                href: tr.dataset.href || '',
                actionUrl: tr.dataset.actionUrl || '',
                status: tr.dataset.status || '',
                tone: tr.dataset.tone || 'todo',
                progress: parseInt(tr.dataset.progress, 10) || 0,
                department: tr.dataset.department || '',
                content: tr.dataset.content || '',
                subtaskCount: parseInt(tr.dataset.subtaskCount, 10) || 0,
                followupCount: parseInt(tr.dataset.followupCount, 10) || 0,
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
    // 一列几十张就把三/四列拉成一面墙，翻两屏还看不到底。要全量再点展开，
    // 展开后列体限高并内部滚动，避免某列独占整页高度把其他列甩到屏幕外。
    var BOARD_COL_LIMIT = 20;
    var expandedCols = {};
    var showDone = false;        // 完成列默认不渲染，点顶部按钮才出现
    var activePop = null;        // 当前展开的卡片面板：{id, kind}

    // 三个快捷动作的图标：全部 inline SVG，不引图标库。
    // 状态与进度=清单勾选，子任务=加号，跟进=对话气泡。
    // 「设置进度」不再单独占一个图标——它和「更新状态」本来就是一回事，
    // 现在并在同一个面板里（状态胶囊 + 进度输入），腾出的位置给「写跟进」。
    var ICON = {
        status: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 6h8"/><path d="M4 12h6"/><path d="M4 18h5"/><path d="M14 15l3 3 4-4"/></svg>',
        subtask: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M12 5v14"/><path d="M5 12h14"/></svg>',
        followup: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 14a2 2 0 0 1-2 2H8l-4 3V6a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2z"/><path d="M8 8h8"/><path d="M8 12h5"/></svg>'
    };

    var ACTION_LABEL = {
        status: '快捷更新状态与进度',
        subtask: '快捷添加子任务',
        followup: '快捷增加跟进记录'
    };

    var ACTION_ORDER = ['status', 'subtask', 'followup'];

    function iconButton(item, kind) {
        var btn = el('button', 'dr-board__act');
        btn.type = 'button';
        btn.dataset.boardAct = kind;
        btn.dataset.id = item.id;
        btn.title = ACTION_LABEL[kind];
        btn.setAttribute('aria-label', ACTION_LABEL[kind]);
        btn.innerHTML = ICON[kind];
        return btn;
    }

    function popTitle(text) {
        return el('div', 'dr-board__pop-title', text);
    }

    function buildSubtaskPanel(item) {
        var form = el('form', 'dr-board__pop');
        form.dataset.boardForm = 'subtask';
        form.dataset.id = item.id;
        form.appendChild(popTitle('添加子任务'));
        var input = el('input', 'dr-board__pop-input');
        input.type = 'text';
        input.name = 'title';
        input.maxLength = 200;
        input.placeholder = '子任务名称，回车即添加';
        input.setAttribute('aria-label', '新子任务名称');
        form.appendChild(input);
        var row = el('div', 'dr-board__pop-row dr-board__pop-row--end');
        var submit = el('button', 'dr-board__pop-submit', '添加');
        submit.type = 'submit';
        row.appendChild(submit);
        form.appendChild(row);
        return form;
    }

    function buildFollowupPanel(item) {
        var form = el('form', 'dr-board__pop');
        form.dataset.boardForm = 'followup';
        form.dataset.id = item.id;
        form.appendChild(popTitle('写跟进'));
        var input = el('input', 'dr-board__pop-input');
        input.type = 'text';
        input.name = 'content';
        input.maxLength = 2000;
        input.placeholder = '这次推进了什么，回车即记录';
        input.setAttribute('aria-label', '跟进内容');
        form.appendChild(input);
        var row = el('div', 'dr-board__pop-row dr-board__pop-row--end');
        var submit = el('button', 'dr-board__pop-submit', '记录');
        submit.type = 'submit';
        row.appendChild(submit);
        form.appendChild(row);
        return form;
    }

    // 状态与进度是同一件事：胶囊按四态的默认进度带出，要精确百分比就在下面填数。
    // 拆成两个图标只会让人在两个面板之间来回切。
    function buildStatusPanel(item) {
        var form = el('form', 'dr-board__pop');
        form.dataset.boardForm = 'status';
        form.dataset.id = item.id;
        form.appendChild(popTitle('更新状态与进度'));
        var chips = el('div', 'dr-board__pop-chips dr-board__pop-chips--status');
        STATUS_ORDER.forEach(function (status) {
            var chip = el('button', 'dr-board__chip dr-board__chip--' + STATUS_TONE[status], status);
            chip.type = 'button';
            chip.dataset.boardStatus = status;
            chip.dataset.id = item.id;
            if (status === item.status) chip.classList.add('is-active');
            chips.appendChild(chip);
        });
        form.appendChild(chips);

        var row = el('div', 'dr-board__pop-row');
        var input = el('input', 'dr-board__pop-input');
        input.type = 'number';
        input.name = 'progress';
        input.min = '0';
        input.max = '100';
        input.step = '5';
        input.value = String(item.progress);
        input.placeholder = '进度 %';
        input.setAttribute('aria-label', '工作进度百分比');
        var submit = el('button', 'dr-board__pop-submit', '保存');
        submit.type = 'submit';
        row.appendChild(input);
        row.appendChild(submit);
        form.appendChild(row);
        return form;
    }

    function buildPanel(item, kind) {
        if (kind === 'subtask') return buildSubtaskPanel(item);
        if (kind === 'followup') return buildFollowupPanel(item);
        return buildStatusPanel(item);
    }

    function buildCard(item) {
        var card = el('div', 'dr-board__card');
        var done = item.status === STATUS_DONE;

        // 头行：左侧部门，右侧三个快捷动作，同一基线对齐。
        // 动作从右下角搬到右上角后，卡片底部只剩进度与计数，视线先落在内容上，
        // 找操作时又不用先扫到底部；部门与正文之间用一条浅发丝线分开。
        var head = el('div', 'dr-board__card-head');
        head.appendChild(el('span', 'dr-board__card-dept', item.department || '—'));
        if (!done) {
            var actions = el('div', 'dr-board__actions');
            ACTION_ORDER.forEach(function (kind) {
                actions.appendChild(iconButton(item, kind));
            });
            head.appendChild(actions);
        }
        card.appendChild(head);

        var link = el('a', 'dr-board__card-link');
        link.href = item.href;
        link.appendChild(el('span', 'dr-board__card-text', item.content || '（无内容）'));

        var meta = el('div', 'dr-board__meta');
        meta.appendChild(el('span', 'dr-board__meta-date', (item.date || '').slice(5) + ' ' + item.time));
        // 已完成的记录只标「已完成」：截至日期是历史事实，再标逾期会误导
        var due = el('span', 'dr-board__meta-due', done ? '已完成' : dueText(item));
        if (!done && item.dueNote !== null && !isNaN(item.dueNote) && item.dueNote < 0) {
            due.classList.add('is-overdue');
        }
        meta.appendChild(due);
        link.appendChild(meta);

        var bar = el('div', 'dr-board__bar');
        var fill = el('span', 'dr-board__bar-fill');
        fill.style.width = Math.max(0, Math.min(100, item.progress)) + '%';
        bar.appendChild(fill);
        var foot = el('div', 'dr-board__foot');
        foot.appendChild(bar);
        foot.appendChild(el('span', 'dr-board__pct', item.progress + '%'));
        // 子任务数与跟进数合成一条：分开两个标签在两百来像素的卡片里必然换行，
        // 把进度条挤成单独一行。合成一条超长时省略，title 里给全。
        var counts = [];
        if (item.subtaskCount > 0) counts.push(item.subtaskCount + ' 子任务');
        if (item.followupCount > 0) counts.push(item.followupCount + ' 跟进');
        if (counts.length) {
            var badge = el('span', 'dr-board__counts', counts.join(' · '));
            badge.title = counts.join('，');
            foot.appendChild(badge);
        }
        link.appendChild(foot);
        card.appendChild(link);

        if (!done && activePop && String(activePop.id) === String(item.id)) {
            card.appendChild(buildPanel(item, activePop.kind));
        }
        return card;
    }

    function renderBoard(host, rows) {
        host.innerHTML = '';
        var doneCount = rows.filter(function (r) { return r.status === STATUS_DONE; }).length;

        // 顶部一条：左侧说明当前铺了几列，右侧是完成列的开关。
        // 完成列不是「删除」，只是收起——按钮上带条数，才看得出有没有东西可看。
        var toolbar = el('div', 'dr-board__toolbar');
        toolbar.appendChild(el('span', 'dr-board__toolbar-hint',
            '共 ' + rows.length + ' 条 · 卡片右上角可直接改进度、加子任务、写跟进'));
        var toggle = el('button', 'dr-board__toggle');
        toggle.type = 'button';
        toggle.dataset.boardToggleDone = '1';
        toggle.setAttribute('aria-expanded', showDone ? 'true' : 'false');
        toggle.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="' +
            (showDone ? '18 15 12 9 6 15' : '6 9 12 15 18 9') + '"/></svg>';
        toggle.appendChild(el('span', '', (showDone ? '隐藏已完成' : '显示已完成') + ' ' + doneCount));
        toolbar.appendChild(toggle);
        host.appendChild(toolbar);

        var grid = el('div', 'dr-board__grid' + (showDone ? ' dr-board__grid--done' : ''));

        STATUS_ORDER.forEach(function (status) {
            if (status === STATUS_DONE && !showDone) return;
            var mine = rows.filter(function (r) { return r.status === status; });
            var tone = STATUS_TONE[status] || 'todo';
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
                body.appendChild(buildCard(item));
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

        // 面板打开后把焦点交给输入框：键盘用户不用再 Tab 找一遍
        if (activePop) {
            var field = host.querySelector('.dr-board__pop-input');
            if (field) field.focus({ preventScroll: true });
        }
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
            activePop = null;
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

        // -------- 卡片快捷动作：POST 到该记录的 board-action，成功后就地更新 --------
        function csrfToken() {
            var fromHost = board.getAttribute('data-csrf');
            if (fromHost) return fromHost;
            var meta = document.querySelector('meta[name="csrf-token"]');
            if (meta) return meta.getAttribute('content');
            var match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
            return match ? decodeURIComponent(match[1]) : '';
        }

        function findRow(id) {
            for (var i = 0; i < rows.length; i++) {
                if (String(rows[i].id) === String(id)) return rows[i];
            }
            return null;
        }

        function postAction(item, payload) {
            if (!item || !item.actionUrl) return Promise.reject(new Error('no url'));
            var body = new URLSearchParams();
            Object.keys(payload).forEach(function (key) { body.append(key, payload[key]); });
            return fetch(item.actionUrl, {
                method: 'POST',
                headers: {
                    'X-Requested-With': 'XMLHttpRequest',
                    'X-CSRFToken': csrfToken(),
                    'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8'
                },
                credentials: 'same-origin',
                body: body.toString()
            }).then(function (resp) {
                return resp.json().catch(function () { return {}; }).then(function (data) {
                    if (!resp.ok || !data.ok) throw new Error(data.message || '保存失败');
                    return data;
                });
            });
        }

        function applyResult(item, data) {
            if (data.status) {
                item.status = data.status;
                item.tone = STATUS_TONE[data.status] || 'todo';
            }
            if (typeof data.progress === 'number') item.progress = data.progress;
            if (typeof data.subtaskCount === 'number') item.subtaskCount = data.subtaskCount;
            if (typeof data.followupCount === 'number') item.followupCount = data.followupCount;
            activePop = null;
            paint();
        }

        function fail(err) {
            window.alert(err && err.message ? err.message : '保存失败，请重试');
        }

        // 完成是终点：之后进度与子任务都会锁死，误点代价高，先确认一次
        function confirmDone() {
            return window.confirm('标记完成后，进度与子任务将锁定，不能再修改。确定吗？');
        }

        function submitProgress(item, raw) {
            var pct = parseInt(raw, 10);
            if (isNaN(pct)) pct = 0;
            pct = Math.max(0, Math.min(100, pct));
            if (pct === 100 && item.status !== STATUS_DONE && !confirmDone()) return;
            postAction(item, { action: 'progress', progress: String(pct) })
                .then(function (data) { applyResult(item, data); })
                .catch(fail);
        }

        function submitStatus(item, status) {
            if (status === STATUS_DONE && !confirmDone()) return;
            postAction(item, { action: 'status', status: status })
                .then(function (data) { applyResult(item, data); })
                .catch(fail);
        }

        function submitSubtask(item, title) {
            var text = (title || '').trim();
            if (!text) return;
            postAction(item, { action: 'subtask', title: text })
                .then(function (data) { applyResult(item, data); })
                .catch(fail);
        }

        function submitFollowup(item, content) {
            var text = (content || '').trim();
            if (!text) return;
            postAction(item, { action: 'followup', content: text })
                .then(function (data) { applyResult(item, data); })
                .catch(fail);
        }

        tabList.forEach(function (tab) {
            tab.addEventListener('click', function () { show(tab.dataset.view); });
        });

        board.addEventListener('click', function (e) {
            var toggleDone = e.target.closest('[data-board-toggle-done]');
            if (toggleDone) {
                showDone = !showDone;
                activePop = null;
                renderBoard(board, rows);
                return;
            }

            var more = e.target.closest('[data-board-more]');
            if (more) {
                var status = more.dataset.boardMore;
                expandedCols[status] = !expandedCols[status];
                renderBoard(board, rows);
                return;
            }

            var act = e.target.closest('[data-board-act]');
            if (act) {
                var id = act.dataset.id;
                var kind = act.dataset.boardAct;
                activePop = (activePop && activePop.id === id && activePop.kind === kind)
                    ? null : { id: id, kind: kind };
                renderBoard(board, rows);
                return;
            }

            // 头行（部门那一行）现在在整卡链接之外，点空白处也要能进详情，
            // 否则卡片上半截像块死区
            var head = e.target.closest('.dr-board__card-head');
            if (head) {
                var cardLink = head.closest('.dr-board__card').querySelector('.dr-board__card-link');
                if (cardLink) window.location.href = cardLink.href;
                return;
            }

            var statusBtn = e.target.closest('[data-board-status]');
            if (statusBtn) {
                submitStatus(findRow(statusBtn.dataset.id), statusBtn.dataset.boardStatus);
            }
        });

        board.addEventListener('submit', function (e) {
            var form = e.target.closest('[data-board-form]');
            if (!form) return;
            e.preventDefault();
            var item = findRow(form.dataset.id);
            if (!item) return;
            var kind = form.dataset.boardForm;
            if (kind === 'subtask') {
                submitSubtask(item, form.querySelector('[name="title"]').value);
            } else if (kind === 'followup') {
                submitFollowup(item, form.querySelector('[name="content"]').value);
            } else {
                // 状态面板里的数字行：走 progress 口径，进度反过来决定状态
                submitProgress(item, form.querySelector('[name="progress"]').value);
            }
        });

        // Esc 收起面板：和大多数就地编辑一致，不强迫点空白
        document.addEventListener('keydown', function (e) {
            if (e.key !== 'Escape' || !activePop) return;
            activePop = null;
            paint();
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
