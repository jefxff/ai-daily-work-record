# -*- coding: utf-8 -*-
"""登录跳转目标的白名单契约（审查 Q-05）。

回归来源：``_safe_next`` 原先只拒 ``scheme``/``netloc`` 与 ``//`` 开头。浏览器会
把反斜杠当路径分隔符归一化，``/\\evil.com`` 能过校验、在浏览器侧变成
``//evil.com`` 的协议相对地址，于是跳到外站。这里钉住三类输入：

1. 正常站内路径原样放行；
2. 反斜杠与控制字符一律回首页；
3. 绝对 URL / 协议相对 URL / 非 ``/`` 开头一律回首页。
"""

from django.test import SimpleTestCase

from .views_auth import _safe_next


class SafeNextTests(SimpleTestCase):
    """登录后跳转目标只允许站内相对路径。"""

    def test_plain_path_is_kept(self):
        self.assertEqual(_safe_next('/daily_record/?page=2'), '/daily_record/?page=2')

    def test_empty_falls_back_to_home(self):
        self.assertEqual(_safe_next(''), '/')
        self.assertEqual(_safe_next(None), '/')

    def test_backslash_is_rejected(self):
        # 浏览器会把 /\evil.com 归一化成 //evil.com
        self.assertEqual(_safe_next('/\\evil.com'), '/')
        self.assertEqual(_safe_next('\\evil.com'), '/')
        self.assertEqual(_safe_next('/a\\b'), '/')

    def test_control_chars_are_rejected(self):
        self.assertEqual(_safe_next('/a\r\nSet-Cookie: x=1'), '/')
        self.assertEqual(_safe_next('/a\tb'), '/')
        self.assertEqual(_safe_next('/a\x7fb'), '/')

    def test_absolute_and_scheme_relative_are_rejected(self):
        self.assertEqual(_safe_next('https://evil.com/'), '/')
        self.assertEqual(_safe_next('//evil.com/'), '/')
        self.assertEqual(_safe_next('javascript:alert(1)'), '/')
        self.assertEqual(_safe_next('daily_record/'), '/')
