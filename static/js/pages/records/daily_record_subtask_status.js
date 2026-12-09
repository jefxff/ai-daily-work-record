/* ============================================================================
   子任务状态 ↔ 进度联动
   ----------------------------------------------------------------------------
   主表单的状态胶囊已经带出 0/50/20/100，但详情页的行内编辑与新增页的
   子任务表格此前是纯表单字段：改「状态」不碰「进度」，于是存下「进行中 0%」
   这种自相矛盾的组合（进度条不动，项目进度也不动）。

   口径与 records/daily_status.py 的 DEFAULT_PROGRESS 保持一致：
   未完成 0 / 进行中 50 / 受阻 20 / 完成 100；
   「进行中」保留手填值，只有落在 0 或 100 这两个端点时才落到 50。
   服务端 _progress_for_status 做同样兜底，脚本没跑到也不会存错。

   用事件委托绑在 document 上：详情页的 <details> 与新增页的追加行都是
   静态 DOM，弹窗是 shell.js 注入后重新执行 script，两种场景都能命中。
   ========================================================================== */
(function () {
    'use strict';

    var PRESET = {'未完成': 0, '进行中': 50, '受阻': 20, '完成': 100};
    var FLAG = 'drSubtaskStatusReady';

    function clamp(val) {
        var n = parseInt(val, 10);
        if (isNaN(n)) return 0;
        return Math.max(0, Math.min(100, n));
    }

    function sync(select) {
        var box = select.closest('.dr-inline-form__grid, .dr-subtask-editor__row');
        if (!box) return;
        var input = box.querySelector('[data-dr-subtask-progress]');
        if (!input) return;

        var status = select.value;
        var current = clamp(input.value);
        var next = PRESET[status];
        if (next === undefined) return;
        if (status === '进行中' && current !== 0 && current !== 100) next = current;
        input.value = next;
    }

    function bind() {
        if (document[FLAG]) return;
        document[FLAG] = true;
        document.addEventListener('change', function (event) {
            var target = event.target;
            if (target && target.matches && target.matches('[data-dr-subtask-status]')) {
                sync(target);
            }
        });
    }

    bind();
    document.addEventListener('DOMContentLoaded', bind);
})();
