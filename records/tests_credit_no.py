"""业务单号的唯一性契约（审查 P0-8）。

回归来源：``records/serials.py`` 的 ``max(序号) + 1`` 取号非原子，
``records/models.py`` 的 ``credit_no`` 只有 ``db_index`` 没有唯一约束，
``records/views.py`` 的 ``after_save`` 又是「先保存后补号」。三者叠加，
并发两个请求可以取到同一号并各自落库，下游对账无从发现。

这里的用例把两条不变式钉死：
1. DB 层拒绝重复的非空单号（条件唯一约束）；
2. 多条历史空单号（NULL）可以共存，不会因为加约束而迁移失败；
3. 取号遇到并发撞号时重新取号，而不是把 IntegrityError 抛给用户。
"""

from datetime import date

from django.db import IntegrityError, transaction
from django.test import TestCase

from .models import CustomerCredit
from .serials import assign_serial, next_serial


def make_credit(**kwargs):
    defaults = dict(
        proposal_date=date(2026, 12, 1),
        customer_name='单号测试客户',
        customer_type='普通客户',
        salesperson='张三',
        result='通过',
    )
    defaults.update(kwargs)
    return CustomerCredit.objects.create(**defaults)


class CreditNoUniqueTests(TestCase):
    """credit_no 的条件唯一约束。"""

    def test_duplicate_credit_no_rejected_by_db(self):
        make_credit(credit_no='KQ-202612-001')
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                make_credit(credit_no='KQ-202612-001')

    def test_multiple_null_credit_no_allowed(self):
        """历史单没有单号：条件约束让多条 NULL 共存（archive_no 先例）。"""
        make_credit(credit_no=None)
        make_credit(credit_no=None)
        make_credit()
        self.assertEqual(
            CustomerCredit.objects.filter(credit_no__isnull=True).count(), 3)

    def test_empty_string_not_treated_as_duplicate(self):
        """空串不算单号：约束条件排除 ''，两条空串不会互相撞。"""
        make_credit(credit_no='')
        make_credit(credit_no='')
        self.assertEqual(CustomerCredit.objects.filter(credit_no='').count(), 2)


class SerialAssignTests(TestCase):
    """取号在撞号时重试，而不是抛 500。"""

    def test_next_serial_increments_within_month(self):
        make_credit(credit_no='KQ-202612-001')
        self.assertEqual(next_serial(CustomerCredit, 'credit_no', 'KQ'),
                         'KQ-202612-002')

    def test_assign_serial_retries_on_conflict(self):
        """并发已占号时重新取号，最终拿到不同的号。"""
        make_credit(credit_no='KQ-202612-001')
        obj = make_credit()
        assigned = assign_serial(obj, 'credit_no', 'KQ')
        obj.refresh_from_db()
        self.assertEqual(obj.credit_no, assigned)
        self.assertNotEqual(assigned, 'KQ-202612-001')
        self.assertEqual(
            CustomerCredit.objects.filter(credit_no=assigned).count(), 1)
