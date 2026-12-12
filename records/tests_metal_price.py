"""金属价格刷新的数据安全契约（审查 P0-9）。

回归来源：``fetch_and_save_prices`` 原先是「先删当天旧数据 → 再抓取 →
抓取失败落回示例价」。于是抓取失败的那一次刷新会把当天**正确的**价格
替换成示例价，且删除与写入不在同一事务内，中途异常留下「当天无价」。

这里的用例把三条不变式钉死：
1. 抓取失败 ⇒ 当天既有价格一行不动；
2. 抓取成功 ⇒ 当天价格整体替换，不残留旧行；
3. 落库中途异常 ⇒ 事务回滚，当天旧数据完好。
"""

from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from . import metal_price_service as svc
from .models import MetalPrice


class MetalPriceRefreshSafetyTests(TestCase):
    """抓取失败不得覆盖既有价格。"""

    def setUp(self):
        self.today = timezone.localdate()

    def _seed_today(self):
        """写入一条「当天已抓到的正确价格」。"""
        row = MetalPrice.objects.create(
            metal_name='1#铜', price=Decimal('70000.00'), unit='元/吨',
            price_change=Decimal('120.00'),
        )
        # crawl_date 是 auto_now_add，落库后按实际值校正断言口径
        row.refresh_from_db()
        return row

    def test_crawl_failure_keeps_existing_prices(self):
        row = self._seed_today()
        before = list(MetalPrice.objects.values_list('metal_name', 'price', 'crawl_date'))

        with mock.patch.object(svc, 'crawl_metal_prices', return_value=[]):
            saved = svc.fetch_and_save_prices(use_sample=False)

        self.assertEqual(saved, [], '抓取失败应返回空列表，不写入示例价')
        after = list(MetalPrice.objects.values_list('metal_name', 'price', 'crawl_date'))
        self.assertEqual(after, before, '抓取失败时当天既有价格必须逐行保持不变')
        self.assertTrue(MetalPrice.objects.filter(pk=row.pk).exists())

    def test_crawl_success_replaces_today_prices(self):
        self._seed_today()
        fetched = [{'metal_name': '1#铜', 'price': 71000, 'unit': '元/吨',
                    'price_change': 300, 'crawl_date': self.today,
                    'crawl_time': timezone.now()}]

        with mock.patch.object(svc, 'crawl_metal_prices', return_value=fetched), \
                mock.patch.object(svc, 'crawl_gold_price', return_value=[]):
            saved = svc.fetch_and_save_prices(use_sample=False)

        self.assertEqual(len(saved), 1)
        rows = MetalPrice.objects.filter(metal_name='1#铜')
        self.assertEqual(rows.count(), 1, '当天只保留最新一次刷新的数据')
        self.assertEqual(rows.first().price, Decimal('71000.00'))

    def test_save_failure_rolls_back_and_keeps_old_rows(self):
        self._seed_today()
        before = MetalPrice.objects.count()
        fetched = [{'metal_name': '1#锌', 'price': 25000, 'unit': '元/吨',
                    'price_change': 10, 'crawl_date': self.today,
                    'crawl_time': timezone.now()}]

        with mock.patch.object(svc, 'crawl_metal_prices', return_value=fetched), \
                mock.patch.object(svc, 'crawl_gold_price', return_value=[]), \
                mock.patch.object(svc, 'save_metal_prices_to_db',
                                  side_effect=RuntimeError('落库炸了')):
            saved = svc.fetch_and_save_prices(use_sample=False)

        self.assertEqual(saved, [])
        self.assertEqual(MetalPrice.objects.count(), before,
                         '落库异常必须整体回滚，当天旧数据不能被删掉')


class RefreshMetalPricesViewTests(TestCase):
    """审查 P1-45：刷新接口只接受 POST，且错误信息不回显内部异常文本。

    原先该视图只有 ``@perm_required``——GET 也能触发一次真实外部抓取并写库，
    浏览器预取或页面里的 <img src> 就能让有权限的账号被动发起写操作。
    """

    def setUp(self):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        self.user = User.objects.create_user(username='mp_poster', password='x')
        self.user.is_superuser = True
        self.user.save(update_fields=['is_superuser'])
        self.client.force_login(self.user)

    def test_get_is_rejected(self):
        resp = self.client.get(reverse('refresh_metal_prices'))
        self.assertEqual(resp.status_code, 405)

    def test_post_error_message_hides_exception_text(self):
        with mock.patch.object(svc, 'fetch_and_save_prices',
                               side_effect=RuntimeError('upstream https://x.test/?key=SECRET')):
            resp = self.client.post(reverse('refresh_metal_prices'))
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        self.assertFalse(payload['success'])
        self.assertNotIn('SECRET', payload['message'])
        self.assertNotIn('upstream', payload['message'])
