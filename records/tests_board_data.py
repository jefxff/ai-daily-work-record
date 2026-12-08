"""看板/日历全量数据接口测试。

背景：列表页只服务端渲染当前页（默认 10 条），看板若按本页行汇总，
「进行中 9 条」会被画成 0。接口要按同一套筛选返回全部记录，
并且口径与列表页一致（只看当前用户）。
"""
import uuid

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from accounts.models import Permission, Role

from .models import DailyRecord

User = get_user_model()


def grant(module, actions=("read",), user=None):
    """每次调用生成独立角色：避免按模块 get_or_create 时动作叠加到他人角色上。"""
    role, _ = Role.objects.get_or_create(
        code=f"t_{module}_{uuid.uuid4().hex[:8]}",
        defaults={"name": f"测试-{module}", "is_active": True},
    )
    for action in actions:
        perm, _ = Permission.objects.get_or_create(
            module=module,
            action=action,
            defaults={"code": f"{module}:{action}", "name": f"{module}-{action}"},
        )
        role.permissions.add(perm)
    if user is not None:
        role.users.add(user)
        if hasattr(user, "_rbac_codes_cache"):
            del user._rbac_codes_cache
    cache.clear()
    return role


class DailyBoardDataTests(TestCase):
    def setUp(self):
        call_command("sync_rbac", verbosity=0)
        self.user = User.objects.create_user("bd_owner", "bd@e.com", "x12345678")
        self.other = User.objects.create_user("bd_other", "bdo@e.com", "x12345678")
        grant("daily_record", ("read",), self.user)
        self.client.force_login(self.user)
        # 12 条进行中：超过列表页默认每页 10 条，正好覆盖「跨页数字对不上」的场景
        for i in range(12):
            DailyRecord.objects.create(
                user=self.user, department="生产部", work_content=f"事项{i}",
                status="进行中", progress=50,
            )
        DailyRecord.objects.create(
            user=self.user, department="业务部", work_content="已完成事项",
            status="完成", progress=100,
        )
        DailyRecord.objects.create(
            user=self.other, department="业务部", work_content="他人事项",
            status="未完成", progress=0,
        )

    def _payload(self, **params):
        resp = self.client.get(reverse("daily_record_board_data"), params)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["ok"])
        return data

    def test_returns_all_records_not_just_first_page(self):
        data = self._payload()
        self.assertEqual(data["total"], 13)          # 12 进行中 + 1 完成
        self.assertEqual(len(data["items"]), 13)
        statuses = [item["status"] for item in data["items"]]
        self.assertEqual(statuses.count("进行中"), 12)

    def test_isolated_to_current_user(self):
        data = self._payload()
        self.assertNotIn("他人事项", [item["content"] for item in data["items"]])

    def test_filters_match_list_page(self):
        data = self._payload(status="完成")
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["items"][0]["status"], "完成")

        data = self._payload(department="生产部")
        self.assertEqual(data["total"], 12)

        data = self._payload(search="已完成")
        self.assertEqual([item["content"] for item in data["items"]], ["已完成事项"])

    def test_item_shape_matches_table_row_fields(self):
        item = self._payload(status="完成")["items"][0]
        for key in ("id", "status", "tone", "progress", "department", "content",
                    "date", "time", "due", "dueNote", "href"):
            self.assertIn(key, item)
        self.assertEqual(item["tone"], "done")
        self.assertEqual(item["href"], reverse("daily_record_detail", args=[item["id"]]))
        self.assertEqual(len(item["date"]), 10)      # YYYY-MM-DD，日历按它落格
        self.assertEqual(len(item["time"]), 5)       # HH:MM

    def test_requires_read_permission(self):
        stranger = User.objects.create_user("bd_stranger", "bds@e.com", "x12345678")
        self.client.force_login(stranger)
        resp = self.client.get(reverse("daily_record_board_data"))
        self.assertIn(resp.status_code, (302, 403))
