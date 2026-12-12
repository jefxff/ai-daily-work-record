"""分类列表的查询条数契约（审查 P1-92）。

回归来源：``category_list`` 原先直接 ``KnowledgeCategory.objects.all()``，而模板
每行要 ``category.parent.name`` 和 ``category.documents.count``——上级分类各查一次、
文档数各查一次，N 行就是 2N+1 条。这里钉住「行数不影响查询条数」：

1. 上级分类经 ``select_related`` 预取，不随行数增加；
2. 文档数经聚合注解一次算完，不再逐行 count。
"""

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from .models import KnowledgeCategory, KnowledgeDocument

PWD = 'X12345678'


def grant(user, *pairs):
    from .tests import grant as _grant
    return _grant(user, *pairs)


class CategoryListQueryTests(TestCase):
    """分类列表的查询条数不随分类数量增长。"""

    def setUp(self):
        self.user = User.objects.create_user('cl_user', 'cl@e.com', PWD, is_active=True)
        grant(self.user, ('knowledge', 'read'))
        self.c = Client()
        self.c.force_login(self.user)

    def _seed(self, count):
        parent = KnowledgeCategory.objects.create(name='根分类', sort_order=0)
        for i in range(count):
            child = KnowledgeCategory.objects.create(
                name=f'子分类{i}', parent=parent, sort_order=i + 1)
            KnowledgeDocument.objects.create(
                title=f'文档{i}', content='正文', category=child)

    def _query_count(self):
        from django.test.utils import CaptureQueriesContext
        from django.db import connection

        with CaptureQueriesContext(connection) as ctx:
            resp = self.c.get(reverse('knowledge_base:category_list'))
            self.assertEqual(resp.status_code, 200)
        return len(ctx)

    def test_query_count_is_flat(self):
        self._seed(1)
        one = self._query_count()
        self._seed(4)
        five = self._query_count()
        self.assertEqual(one, five, '分类行数增加后查询条数不应变化')

    def test_document_count_is_rendered(self):
        self._seed(2)
        resp = self.c.get(reverse('knowledge_base:category_list'))
        html = resp.content.decode()
        # 每个子分类各 1 篇文档，注解值应真的渲染出来，而不是空白。
        self.assertIn('>1<', html.replace(' ', ''))
