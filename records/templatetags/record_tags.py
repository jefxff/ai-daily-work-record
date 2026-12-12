"""每日记录展示用的模板过滤器。

服务列表/详情页的展示层判断：日期换算成「还剩几天 / 已逾期几天」、工作状态
到样式后缀的映射、金额的统一渲染。写成过滤器而不是模型属性，是因为它们
依赖"今天"或纯属展示口径；放在这里也不会给任何其它模块带来迁移或查询负担。
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django import template
from django.utils import timezone

from ..daily_status import default_progress as _status_default_progress
from ..daily_status import tone as _status_tone

register = template.Library()


@register.filter
def status_tone(value):
    """工作状态 → 样式后缀（todo / doing / review / blocked / done）。

    列表、详情、弹窗三处共用这一份映射，CSS 类名不再各写一套 if/elif。
    """
    return _status_tone(value)


@register.filter
def status_default_progress(value):
    """工作状态 → 默认进度，与 daily_status.DEFAULT_PROGRESS 同源。"""
    progress = _status_default_progress(value)
    return progress if progress is not None else ''


@register.filter
def days_until(value):
    """返回距今天的天数：未来为正、今天为 0、已过期为负；空值返回 None。"""
    if not value:
        return None
    return (value - timezone.localdate()).days


@register.filter
def absval(value):
    """取绝对值（模板里把「逾期 -3 天」显示成「已逾期 3 天」）。"""
    try:
        return abs(int(value))
    except (TypeError, ValueError):
        return value


@register.filter
def money(value, digits=2):
    """金额展示：None/空串 → '—'，0 → '¥0.00'（审查 FE-14）。

    列表页此前写 ``{% if row.amount %}¥{{ row.amount|floatformat:2 }}{% else %}—{% endif %}``，
    两个问题：
    1. ``{% if %}`` 判的是真值，金额为 ``Decimal('0')``/``0`` 时落进 else，
       把"实打实的 0 元"显示成「—」（未填写），财务口径上两者完全不同；
    2. 没有 if 守卫的 ``¥{{ row.amount|floatformat:2 }}`` 在 None 时
       ``floatformat`` 返回空串，页面上留下孤零零的「¥」。

    货币符号由过滤器输出，模板里不要再写 ``¥{{ ...|money }}``——否则空值会
    渲染成「¥—」。统一成：None/'' → '—'，其余 → ``¥`` + 千分位 + ``digits`` 位小数。
    与 ``floatformat`` 一样接受字符串数字（表单回填场景）。
    """
    if value is None or value == '':
        return '—'
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return value
    try:
        digits = int(digits)
    except (TypeError, ValueError):
        digits = 2
    quantized = number.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
    return f'¥{quantized:,.{digits}f}'
