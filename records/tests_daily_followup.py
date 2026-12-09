"""项目跟进 / 子任务 / 一键完成的接口与隔离测试。"""
import uuid

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from accounts.models import Permission, Role

from .models import DailyFollowup, DailyRecord, DailySubtask

User = get_user_model()


def grant(module, actions, user):
    role, _ = Role.objects.get_or_create(
        code=f"t_{module}_{uuid.uuid4().hex[:8]}",
        defaults={"name": f"测试-{module}", "is_active": True},
    )
    for action in actions:
        perm, _ = Permission.objects.get_or_create(
            module=module, action=action,
            defaults={"code": f"{module}:{action}", "name": f"{module}-{action}"},
        )
        role.permissions.add(perm)
    role.users.add(user)
    if hasattr(user, "_rbac_codes_cache"):
        del user._rbac_codes_cache
    cache.clear()


class DailyFollowupTests(TestCase):
    def setUp(self):
        call_command("sync_rbac", verbosity=0)
        self.user = User.objects.create_user("pf_owner", "pf@e.com", "x12345678")
        self.other = User.objects.create_user("pf_other", "pfo@e.com", "x12345678")
        grant("daily_record", ("read", "create", "update", "delete"), self.user)
        grant("daily_record", ("read", "update"), self.other)
        self.client.force_login(self.user)

    def _create(self, **extra):
        data = {
            "department": "业务部", "work_content": "完成客户账期表核对",
            "status": "进行中", "progress": "50", "due_date": "",
            "project_name": "客户账期系统改版", "project_sync_followup": "on",
            "subtask_id[]": ["", ""],
            "subtask_title[]": ["拉取客户对账表", "核对原件"],
            "subtask_status[]": ["未完成", "受阻"],
            "subtask_progress[]": ["0", "20"],
            "subtask_parent[]": ["", ""],
        }
        data.update(extra)
        return self.client.post(reverse("daily_record_add"), data)

    def test_add_creates_project_subtasks_and_one_synced_followup(self):
        self.assertEqual(self._create().status_code, 302)
        record = DailyRecord.objects.get(user=self.user)
        self.assertEqual(record.project_name, "客户账期系统改版")
        self.assertEqual(record.subtasks.count(), 2)
        self.assertEqual(DailyFollowup.objects.filter(record=record, source="record").count(), 1)
        self.assertEqual(record.subtasks.order_by("sort_order").first().title, "拉取客户对账表")

    def test_edit_updates_synced_followup_without_duplicate(self):
        self._create()
        record = DailyRecord.objects.get(user=self.user)
        tasks = list(record.subtasks.order_by("sort_order"))
        resp = self.client.post(reverse("daily_record_edit", args=[record.id]), {
            "department": "业务部", "work_content": "改后的进展",
            "status": "完成", "progress": "100", "due_date": "",
            "project_name": "客户账期系统改版", "project_sync_followup": "on",
            "subtask_id[]": [tasks[0].id, tasks[1].id],
            "subtask_title[]": [tasks[0].title, tasks[1].title],
            "subtask_status[]": ["完成", "受阻"],
            "subtask_progress[]": ["100", "20"],
            "subtask_parent[]": ["", ""],
        })
        self.assertEqual(resp.status_code, 302)
        record.refresh_from_db()
        followups = DailyFollowup.objects.filter(record=record, source="record")
        self.assertEqual(followups.count(), 1)
        self.assertEqual(followups.first().content, "改后的进展")
        self.assertEqual(followups.first().status, "完成")

    def test_detail_shows_main_line_and_isolated(self):
        self._create()
        record = DailyRecord.objects.get(user=self.user)
        resp = self.client.get(reverse("daily_record_detail", args=[record.id]))
        self.assertContains(resp, "子任务")
        self.assertContains(resp, "跟进记录")
        self.assertContains(resp, "关联项目")
        self.assertContains(resp, "✓ 标记完成")
        self.client.force_login(self.other)
        self.assertEqual(
            self.client.get(reverse("daily_record_detail", args=[record.id])).status_code, 404)

    def test_quick_complete_and_row_button(self):
        self._create()
        record = DailyRecord.objects.get(user=self.user)
        listing = self.client.get(reverse("daily_record_list"))
        self.assertContains(listing, reverse("daily_record_quick_complete", args=[record.id]))
        resp = self.client.post(reverse("daily_record_quick_complete", args=[record.id]),
                                {"next": reverse("daily_record_detail", args=[record.id])})
        self.assertEqual(resp.status_code, 302)
        record.refresh_from_db()
        self.assertEqual((record.status, record.progress), ("完成", 100))

    def test_subtask_crud_and_followup(self):
        self._create()
        record = DailyRecord.objects.get(user=self.user)
        base = reverse("daily_record_subtask_add", args=[record.id])
        self.assertEqual(self.client.post(base, {"title": "追加项", "status": "进行中", "progress": "50"}).status_code, 302)
        task = DailySubtask.objects.get(record=record, title="追加项")
        self.assertEqual(self.client.post(reverse("daily_record_subtask_edit", args=[record.id, task.id]),
                                          {"title": "改后项", "status": "完成", "progress": "100"}).status_code, 302)
        task.refresh_from_db()
        self.assertEqual((task.title, task.status, task.progress), ("改后项", "完成", 100))
        self.assertEqual(self.client.post(reverse("daily_record_followup_add", args=[record.id]),
                                          {"content": "已与财务确认", "status": "受阻", "subtask": task.id}).status_code, 302)
        self.assertTrue(DailyFollowup.objects.filter(record=record, source="manual", subtask=task).exists())
        self.assertEqual(self.client.post(reverse("daily_record_subtask_delete", args=[record.id, task.id]), {}).status_code, 302)
        self.assertFalse(DailySubtask.objects.filter(pk=task.id).exists())

    def test_other_user_cannot_touch_subtasks(self):
        self._create()
        record = DailyRecord.objects.get(user=self.user)
        task = record.subtasks.first()
        self.client.force_login(self.other)
        for name, args in (
            ("daily_record_subtask_edit", [record.id, task.id]),
            ("daily_record_subtask_delete", [record.id, task.id]),
            ("daily_record_followup_add", [record.id]),
            ("daily_record_quick_complete", [record.id]),
        ):
            self.assertEqual(self.client.post(reverse(name, args=args), {}).status_code, 404)

    def test_subtask_status_drives_progress(self):
        """改状态即带出四态进度；进行中保留手填值，端点值落到 50。"""
        self._create()
        record = DailyRecord.objects.get(user=self.user)
        base = reverse("daily_record_subtask_add", args=[record.id])

        # 追加：选「受阻」但进度仍是 0，服务端应带出 20
        self.client.post(base, {"title": "受阻项", "status": "受阻", "progress": "0"})
        task = DailySubtask.objects.get(record=record, title="受阻项")
        self.assertEqual((task.status, task.progress), ("受阻", 20))

        # 行内编辑：从受阻改成进行中，进度 20 保留（不是端点）
        edit = reverse("daily_record_subtask_edit", args=[record.id, task.id])
        self.client.post(edit, {"title": "受阻项", "status": "进行中", "progress": "20"})
        task.refresh_from_db()
        self.assertEqual((task.status, task.progress), ("进行中", 20))

        # 改成完成：即使提交 0，也按状态置 100
        self.client.post(edit, {"title": "受阻项", "status": "完成", "progress": "0"})
        task.refresh_from_db()
        self.assertEqual((task.status, task.progress), ("完成", 100))

        # 进行中落在 0 端点：带出 50
        self.client.post(edit, {"title": "受阻项", "status": "进行中", "progress": "0"})
        task.refresh_from_db()
        self.assertEqual(task.progress, 50)

    def test_form_subtask_rows_status_drives_progress(self):
        """新增/编辑页提交的子任务行同样按状态带出进度。"""
        self._create()
        record = DailyRecord.objects.get(user=self.user)
        edit = reverse("daily_record_edit", args=[record.id])
        task = record.subtasks.first()
        resp = self.client.post(edit, {
            "department": "业务部", "work_content": "完成客户账期表核对",
            "status": "进行中", "progress": "50",
            "subtask_id[]": [str(task.id)],
            "subtask_title[]": [task.title],
            "subtask_status[]": ["完成"],
            "subtask_progress[]": ["0"],
            "subtask_parent[]": [""],
        })
        self.assertEqual(resp.status_code, 302)
        task.refresh_from_db()
        self.assertEqual((task.status, task.progress), ("完成", 100))

    def test_quick_progress_for_unfinished_and_locked_when_done(self):
        """未完成记录可快捷标记四态；完成态不再接受任何进度/子任务写入。"""
        self._create()
        record = DailyRecord.objects.get(user=self.user)
        url = reverse("daily_record_quick_progress", args=[record.id])

        resp = self.client.post(url, {"status": "受阻", "next": reverse("daily_record_detail", args=[record.id])})
        self.assertEqual(resp.status_code, 302)
        record.refresh_from_db()
        self.assertEqual((record.status, record.progress), ("受阻", 20))

        # 完成记录：快捷进度、子任务增改删、写跟进、编辑提交全部被拒
        self.client.post(reverse("daily_record_quick_complete", args=[record.id]), {})
        record.refresh_from_db()
        self.assertEqual(record.status, "完成")

        task = record.subtasks.first()
        task_count = record.subtasks.count()
        for name, args, data in (
            ("daily_record_quick_progress", [record.id], {"status": "进行中"}),
            ("daily_record_subtask_add", [record.id], {"title": "完成后追加"}),
            ("daily_record_subtask_edit", [record.id, task.id], {"title": "完成后改", "status": "进行中", "progress": "50"}),
            ("daily_record_subtask_delete", [record.id, task.id], {}),
            ("daily_record_followup_add", [record.id], {"content": "完成后跟进"}),
        ):
            self.assertEqual(self.client.post(reverse(name, args=args), data).status_code, 403, name)

        # 编辑页只能改非进度字段，状态/进度/子任务保持完成态
        resp = self.client.post(reverse("daily_record_edit", args=[record.id]), {
            "department": "改后的部门", "work_content": record.work_content,
            "status": "进行中", "progress": "20",
            "subtask_id[]": [], "subtask_title[]": [], "subtask_status[]": [],
            "subtask_progress[]": [], "subtask_parent[]": [],
        })
        self.assertEqual(resp.status_code, 302)
        record.refresh_from_db()
        self.assertEqual((record.status, record.progress), ("完成", 100))
        self.assertEqual(record.department, "改后的部门")
        self.assertEqual(record.subtasks.count(), task_count)

    def test_detail_hides_write_controls_when_done(self):
        """完成态详情页不渲染快捷进度、子任务编辑入口。"""
        self._create()
        record = DailyRecord.objects.get(user=self.user)
        self.client.post(reverse("daily_record_quick_complete", args=[record.id]), {})
        resp = self.client.get(reverse("daily_record_detail", args=[record.id]))
        self.assertNotContains(resp, "快捷标记进度")
        self.assertNotContains(resp, "+ 追加子任务")
        self.assertNotContains(resp, ">编辑</summary>")
        self.assertContains(resp, "进度与子任务已锁定")

    def test_done_edit_form_hides_progress_and_subtask_controls(self):
        """完成态编辑页隐藏进度胶囊和子任务编辑器，保留隐藏字段提交。"""
        self._create()
        record = DailyRecord.objects.get(user=self.user)
        self.client.post(reverse("daily_record_quick_complete", args=[record.id]), {})
        resp = self.client.get(reverse("daily_record_edit", args=[record.id]))
        self.assertNotContains(resp, 'data-status="进行中"')
        self.assertNotContains(resp, 'name="subtask_title[]"')
        self.assertContains(resp, "记录已完成，不能再增加子任务或修改进度")
        self.assertContains(resp, '<input type="hidden" id="progress" name="progress" value="100">')

    def test_board_action_progress_derives_status(self):
        """看板设进度：0 回未完成、1-99 进行中、100 完成，不留自相矛盾的组合。"""
        self._create()
        record = DailyRecord.objects.get(user=self.user)
        url = reverse("daily_record_board_action", args=[record.id])

        resp = self.client.post(url, {"action": "progress", "progress": "60"})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual((data["status"], data["progress"]), ("进行中", 60))
        record.refresh_from_db()
        self.assertEqual((record.status, record.progress), ("进行中", 60))

        self.client.post(url, {"action": "progress", "progress": "0"})
        record.refresh_from_db()
        self.assertEqual((record.status, record.progress), ("未完成", 0))

        # 100 即完成，之后锁死
        self.client.post(url, {"action": "progress", "progress": "100"})
        record.refresh_from_db()
        self.assertEqual((record.status, record.progress), ("完成", 100))
        self.assertEqual(self.client.post(url, {"action": "progress", "progress": "40"}).status_code, 403)

    def test_board_action_status_and_subtask(self):
        """看板改状态按四态带出进度；加子任务继承记录当前状态并更新条数。"""
        self._create()
        record = DailyRecord.objects.get(user=self.user)
        url = reverse("daily_record_board_action", args=[record.id])

        data = self.client.post(url, {"action": "status", "status": "受阻"}).json()
        self.assertEqual((data["status"], data["progress"]), ("受阻", 20))

        data = self.client.post(url, {"action": "subtask", "title": "看板加的子任务"}).json()
        self.assertEqual(data["subtaskCount"], 3)
        task = DailySubtask.objects.get(record=record, title="看板加的子任务")
        self.assertEqual((task.status, task.progress), ("受阻", 20))

        # 非法状态与空标题不留半截数据
        self.assertEqual(self.client.post(url, {"action": "status", "status": "待复核"}).status_code, 400)
        self.assertEqual(self.client.post(url, {"action": "subtask", "title": "   "}).status_code, 400)

    def test_board_action_followup_records_snapshot(self):
        """看板写跟进：落一条 manual 跟进，带当时的记录状态与进度。"""
        self._create()
        record = DailyRecord.objects.get(user=self.user)
        url = reverse("daily_record_board_action", args=[record.id])
        before = DailyFollowup.objects.filter(record=record).count()

        data = self.client.post(url, {"action": "followup", "content": "已和对方确认排期"}).json()
        self.assertEqual(data["followupCount"], before + 1)
        followup = DailyFollowup.objects.filter(record=record, source="manual").latest("id")
        self.assertEqual(followup.content, "已和对方确认排期")
        self.assertEqual((followup.status, followup.progress), (record.status, record.progress))

        # 空内容不留半截数据
        self.assertEqual(
            self.client.post(url, {"action": "followup", "content": "  "}).status_code, 400)

    def test_board_action_isolated_between_users(self):
        """别人的记录既读不到看板数据，也点不动卡片动作。"""
        self._create()
        record = DailyRecord.objects.get(user=self.user)
        self.client.force_login(self.other)
        resp = self.client.post(reverse("daily_record_board_action", args=[record.id]),
                                {"action": "progress", "progress": "30"})
        self.assertEqual(resp.status_code, 404)
        self.client.force_login(self.user)
        payload = self.client.get(reverse("daily_record_board_data")).json()
        item = next(i for i in payload["items"] if i["id"] == record.id)
        self.assertEqual(item["actionUrl"], reverse("daily_record_board_action", args=[record.id]))
        self.assertEqual(item["subtaskCount"], 2)
        self.assertEqual(item["followupCount"], 1)
