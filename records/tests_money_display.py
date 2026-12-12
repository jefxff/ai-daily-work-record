"""金额展示口径的回归测试（对应前端评估 FE-14）。

问题来源：列表页此前用 ``{% if row.amount %}`` 判空，``Decimal('0')`` 落进 else，
把真实的 0 元显示成「—」（未填写）；没有 if 守卫的
``¥{{ row.amount|floatformat:2 }}`` 在 None 时被 ``floatformat`` 渲染成空串，
页面上留下孤零零的「¥」。

统一口径后：None/'' → 「—」，0 → 「¥0.00」，其余按千分位 + 两位小数。
"""

from decimal import Decimal

from django.template import Context, Template
from django.test import SimpleTestCase

from .templatetags.record_tags import money


class MoneyFilterTests(SimpleTestCase):
    def test_none_renders_placeholder(self):
        self.assertEqual(money(None), '—')

    def test_empty_string_renders_placeholder(self):
        self.assertEqual(money(''), '—')

    def test_zero_is_money_not_placeholder(self):
        """0 元是有效金额，不能被当成"未填写"。"""
        self.assertEqual(money(Decimal('0')), '¥0.00')
        self.assertEqual(money(0), '¥0.00')
        self.assertEqual(money('0.00'), '¥0.00')

    def test_rounding_and_thousands_separator(self):
        self.assertEqual(money(Decimal('12.5')), '¥12.50')
        self.assertEqual(money('1234567.891'), '¥1,234,567.89')
        self.assertEqual(money(Decimal('-3.005')), '¥-3.01')

    def test_digits_argument(self):
        self.assertEqual(money(Decimal('1234.6'), 0), '¥1,235')
        self.assertEqual(money(None, 0), '—')

    def test_non_numeric_passes_through(self):
        """脏数据不吞掉，原样透出便于发现。"""
        self.assertEqual(money('abc'), 'abc')

    def test_template_usage_has_single_currency_sign(self):
        """模板里不得再写 ``¥{{ x|money }}``，否则空值渲染成「¥—」。"""
        tpl = Template('{% load record_tags %}{{ amount|money }}')
        self.assertEqual(tpl.render(Context({'amount': None})), '—')
        self.assertEqual(tpl.render(Context({'amount': Decimal('0')})), '¥0.00')
