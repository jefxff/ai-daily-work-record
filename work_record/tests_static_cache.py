"""静态资源缓存头测试（审查 FE-03）。

原实现用 `"v=" in QUERY_STRING` 做子串判断，任何带 `v=` 子串的查询串都会被
下发一年 immutable。手工版本号一旦改名或参数顺序变化，旧文件就会被浏览器
钉死一年，升级后无法失效。这里锁定「只有真正存在 v 参数才长缓存」的口径。
"""

from django.test import RequestFactory, SimpleTestCase

from .static_cache import StaticCacheMiddleware


class StaticCacheMiddlewareTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.middleware = StaticCacheMiddleware(lambda request: _ok_response())

    def _cache_control(self, path, query=""):
        request = self.factory.get(path + (("?" + query) if query else ""))
        response = self.middleware(request)
        return response["Cache-Control"]

    def test_version_param_gets_immutable(self):
        header = self._cache_control("/static/css/app.css", "v=20261211a")
        self.assertIn("immutable", header)
        self.assertIn(str(StaticCacheMiddleware.IMMUTABLE_MAX_AGE), header)

    def test_empty_version_value_gets_short_cache(self):
        # ?v= 空值等于没给版本号，不能当成长缓存
        header = self._cache_control("/static/css/app.css", "v=")
        self.assertNotIn("immutable", header)
        self.assertIn(str(StaticCacheMiddleware.DEFAULT_MAX_AGE), header)

    def test_other_param_containing_v_does_not_get_immutable(self):
        # FE-03 的原始缺陷：nav=1 / x=v=1 命中子串判断
        for query in ("nav=1", "x=v=1", "rev=2", "prefix=v"):
            with self.subTest(query=query):
                header = self._cache_control("/static/css/app.css", query)
                self.assertNotIn("immutable", header, f"{query} 不应命中长缓存")
                self.assertIn(str(StaticCacheMiddleware.DEFAULT_MAX_AGE), header)

    def test_no_query_gets_short_cache(self):
        header = self._cache_control("/static/css/app.css")
        self.assertNotIn("immutable", header)
        self.assertIn(str(StaticCacheMiddleware.DEFAULT_MAX_AGE), header)

    def test_non_static_path_is_untouched(self):
        request = self.factory.get("/records/?v=1")
        response = self.middleware(request)
        self.assertNotIn("Cache-Control", response)

    def test_non_200_is_untouched(self):
        middleware = StaticCacheMiddleware(lambda request: _ok_response(status=404))
        request = self.factory.get("/static/css/app.css?v=20261211a")
        response = middleware(request)
        self.assertNotIn("Cache-Control", response)


def _ok_response(status=200):
    from django.http import HttpResponse

    return HttpResponse("x", status=status)
