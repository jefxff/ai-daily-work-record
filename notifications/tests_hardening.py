"""notifications 的改造验收测试（对应技术审计报告 v4 的 #11）。

核心断言：
- 调度逻辑与"谁来触发"解耦——run_due_tasks 可被进程内线程和独立进程共用；
- should_stop 能在收到退出信号时中断本轮，不需要等所有任务跑完；
- 进程内调度由显式开关（NOTIFICATIONS_SCHEDULER_INPROCESS）控制，
  且测试进程里绝不会被常驻线程污染。
"""

import threading
from io import StringIO

from django.conf import settings
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from . import scheduler
from .models import ScheduledTask


class RunDueTasksTests(TestCase):
    def setUp(self):
        # 种子数据里的任务可能被启用，统一关掉，保证断言只针对本用例创建的任务
        ScheduledTask.objects.update(enabled=False)
        # 该 code 由迁移 0004 种子数据预置，用 update_or_create 避免唯一键冲突
        self.task, _ = ScheduledTask.objects.update_or_create(
            code="check_daily_incomplete",
            defaults={
                "name": "每日记录未完成提醒",
                "enabled": True,
                "trigger_type": ScheduledTask.TriggerType.INTERVAL,
                "interval_minutes": 60,
                "last_run_at": None,
                "last_status": "idle",
                "params": {"skip_history": True},
            },
        )

    def test_due_task_is_executed_once(self):
        ran = scheduler.run_due_tasks()
        self.assertEqual(ran, 1)
        self.task.refresh_from_db()
        self.assertIn(self.task.last_status, ("success", "fail"))
        self.assertIsNotNone(self.task.last_run_at)
        # 刚跑过，间隔未到 → 第二轮不应重复执行
        self.assertEqual(scheduler.run_due_tasks(), 0)

    def test_should_stop_breaks_the_round(self):
        """收到退出信号时本轮立即中断，不执行任何任务。"""
        ran = scheduler.run_due_tasks(should_stop=lambda: True)
        self.assertEqual(ran, 0)
        self.task.refresh_from_db()
        self.assertIsNone(self.task.last_run_at)

    def test_disabled_task_is_skipped(self):
        ScheduledTask.objects.filter(pk=self.task.pk).update(enabled=False)
        self.assertEqual(scheduler.run_due_tasks(), 0)


class RunSchedulerCommandTests(TestCase):
    def setUp(self):
        ScheduledTask.objects.update(enabled=False)
        # 该 code 由迁移 0004 种子数据预置，用 update_or_create 避免唯一键冲突
        self.task, _ = ScheduledTask.objects.update_or_create(
            code="check_daily_incomplete",
            defaults={
                "name": "每日记录未完成提醒",
                "enabled": True,
                "trigger_type": ScheduledTask.TriggerType.INTERVAL,
                "interval_minutes": 60,
                "last_run_at": None,
                "last_status": "idle",
                "params": {"skip_history": True},
            },
        )

    def test_once_flag_runs_and_exits(self):
        """--once 是排障入口：跑一轮就退出，不会常驻。"""
        out = StringIO()
        call_command("run_scheduler", "--once", "--no-worker", stdout=out)
        self.assertIn("已执行 1 个到期任务", out.getvalue())
        self.task.refresh_from_db()
        self.assertIsNotNone(self.task.last_run_at)

    @override_settings(NOTIFICATIONS_SCHEDULER_INPROCESS=True)
    def test_warns_when_inprocess_scheduler_is_on(self):
        """进程内已有一份调度线程时必须告警，否则定时任务会被执行两次。"""
        out = StringIO()
        call_command("run_scheduler", "--once", "--no-worker", stdout=out)
        self.assertIn("NOTIFICATIONS_SCHEDULER_INPROCESS", out.getvalue())


class InProcessSchedulerTests(TestCase):
    def test_flag_exists_in_settings(self):
        self.assertTrue(hasattr(settings, "NOTIFICATIONS_SCHEDULER_INPROCESS"))

    def test_no_background_thread_in_test_process(self):
        """manage.py test 下不能起常驻线程，否则测试之间互相污染。"""
        names = [t.name for t in threading.enumerate()]
        self.assertNotIn("notify-scheduler", names)
        self.assertNotIn("notify-worker", names)

    def test_heartbeats_are_keyed(self):
        """心跳键供通知中心页面展示"调度器是否活着"。"""
        self.assertIn("scheduler", scheduler.HEARTBEATS)
        self.assertIn("worker", scheduler.HEARTBEATS)
        self.assertIsInstance(scheduler.worker_alive(), bool)

    def test_heartbeat_file_is_visible_to_other_process(self):
        """独立进程模式：web 进程只能靠心跳文件判断调度器存活。

        模拟方式：写入心跳文件后清空进程内 HEARTBEATS（等价于"另一个进程"），
        heartbeat_ts / scheduler_alive 仍应读到文件里的时间戳。
        """
        import tempfile

        old = dict(scheduler.HEARTBEATS)
        try:
            with tempfile.TemporaryDirectory() as tmp, \
                    override_settings(SCHEDULER_HEARTBEAT_DIR=tmp):
                scheduler.record_heartbeat("scheduler")
                scheduler.HEARTBEATS["scheduler"] = None
                self.assertIsNotNone(scheduler.heartbeat_ts("scheduler"))
                self.assertTrue(scheduler.scheduler_alive())
        finally:
            scheduler.HEARTBEATS.update(old)

    def test_missing_heartbeat_file_reports_not_alive(self):
        """没有任何心跳（web 进程刚启动、run_scheduler 未拉起）时不能误报运行中。"""
        import tempfile

        old = dict(scheduler.HEARTBEATS)
        try:
            with tempfile.TemporaryDirectory() as tmp, \
                    override_settings(SCHEDULER_HEARTBEAT_DIR=tmp):
                scheduler.HEARTBEATS["scheduler"] = None
                self.assertIsNone(scheduler.heartbeat_ts("scheduler"))
                self.assertFalse(scheduler.scheduler_alive())
        finally:
            scheduler.HEARTBEATS.update(old)

    def test_next_run_at_for_interval_task(self):
        task = ScheduledTask(
            enabled=True,
            trigger_type=ScheduledTask.TriggerType.INTERVAL,
            interval_minutes=30,
            last_run_at=timezone.now(),
        )
        nxt = scheduler.next_run_at(task)
        self.assertIsNotNone(nxt)
        self.assertGreater(nxt, timezone.now())


class AnnounceLinkProtocolTests(TestCase):
    """审查 FE-01：系统公告 link 的协议白名单。

    公告链接会被前端直接写进 ``location.href`` 与 ``<a href>``，管理员填
    ``javascript:`` 就等于对全体用户注入脚本，因此入库前必须收口。
    """

    def test_javascript_scheme_is_rejected(self):
        from .services import safe_link

        self.assertEqual(safe_link('javascript:alert(1)'), '')
        self.assertEqual(safe_link('JavaScript:alert(1)'), '')
        self.assertEqual(safe_link('  javascript:alert(1)  '), '')

    def test_data_and_vbscript_schemes_are_rejected(self):
        from .services import safe_link

        self.assertEqual(safe_link('data:text/html,<script>alert(1)</script>'), '')
        self.assertEqual(safe_link('vbscript:msgbox(1)'), '')

    def test_relative_path_is_allowed(self):
        from .services import safe_link

        self.assertEqual(safe_link('/daily_record/'), '/daily_record/')
        self.assertEqual(safe_link('/records/customer_credit/3/'), '/records/customer_credit/3/')

    def test_protocol_relative_url_is_rejected(self):
        from .services import safe_link

        # //evil.example.com 会被浏览器当成跨站绝对地址
        self.assertEqual(safe_link('//evil.example.com/x'), '')

    def test_http_and_https_are_allowed(self):
        from .services import safe_link

        self.assertEqual(safe_link('https://example.com/a'), 'https://example.com/a')
        self.assertEqual(safe_link('HTTP://example.com/a'), 'HTTP://example.com/a')

    def test_empty_stays_empty(self):
        from .services import safe_link

        self.assertEqual(safe_link(''), '')
        self.assertEqual(safe_link(None), '')

    def test_announce_sanitizes_link_before_persisting(self):
        from django.contrib.auth import get_user_model

        from . import services
        from .models import Notification, NotificationTemplate

        NotificationTemplate.objects.update_or_create(
            code='system_announcement',
            defaults={
                'name': '系统公告',
                'title_template': '{{ title }}',
                'content_template': '{{ content }}',
                'category': 'announcement',
            },
        )
        admin = get_user_model().objects.create_user(
            username='ann_admin', password='x', is_staff=True,
        )
        target = get_user_model().objects.create_user(
            username='ann_target', password='x',
        )
        services.announce(
            '标题', '正文', created_by=admin,
            link='javascript:alert(1)', recipients=[target],
        )
        row = Notification.objects.filter(recipient=target).first()
        self.assertIsNotNone(row)
        # 落库的 link 已被清空，前端拿到空值就不会赋值给 href/location
        self.assertEqual(row.link, '')


class AnnounceParamValidationTests(TestCase):
    """审查 P1-58：公告 priority / expires_days 入口校验。

    priority 原样落库不比对 choices；expires_days 可为负 → expires_at 算成
    过去时间 → 入队即被判 expired，收件人永远收不到。两者都是「不报错但
    结果全错」的静默失败。
    """

    def setUp(self):
        from django.contrib.auth import get_user_model

        self.admin = get_user_model().objects.create_user(
            username='ann_param_admin', password='x', is_staff=True, is_superuser=True,
        )
        self.client.force_login(self.admin)

    def test_negative_expires_days_is_rejected(self):
        response = self.client.post('/notifications/announce/', {
            'title': '标题', 'content': '正文', 'expires_days': '-5',
        })
        self.assertEqual(response.status_code, 422)
        self.assertIn('expires_days', response.context['errors'])

    def test_oversized_expires_days_is_rejected(self):
        response = self.client.post('/notifications/announce/', {
            'title': '标题', 'content': '正文', 'expires_days': '400',
        })
        self.assertEqual(response.status_code, 422)
        self.assertIn('expires_days', response.context['errors'])

    def test_invalid_priority_is_rejected(self):
        response = self.client.post('/notifications/announce/', {
            'title': '标题', 'content': '正文', 'priority': 'urgent',
        })
        self.assertEqual(response.status_code, 422)
        self.assertIn('priority', response.context['errors'])

    def test_javascript_link_is_rejected_at_form(self):
        response = self.client.post('/notifications/announce/', {
            'title': '标题', 'content': '正文', 'link': 'javascript:alert(1)',
        })
        self.assertEqual(response.status_code, 422)
        self.assertIn('link', response.context['errors'])
