"""静态资源缓存头中间件（审计 FE-06）。

项目未使用 WhiteNoise/Nginx，静态文件由 Django staticfiles 视图直接返回。
模板中的项目 CSS/JS 已带 `?v=` 手工版本号，命中版本号时下发一年 immutable，
未命中时保持短缓存，避免升级后旧缓存无法失效。
"""

from urllib.parse import parse_qs

from django.conf import settings


class StaticCacheMiddleware:
    IMMUTABLE_MAX_AGE = 31536000
    DEFAULT_MAX_AGE = 3600

    def __init__(self, get_response):
        self.get_response = get_response
        self.static_url = getattr(settings, "STATIC_URL", "/static/")

    def __call__(self, request):
        response = self.get_response(request)
        path = request.path or ""
        if not path.startswith(self.static_url):
            return response
        if response.status_code not in (200, 304):
            return response

        # 审查 FE-03：原实现用 `"v=" in QUERY_STRING` 做子串判断，`?nav=1`、
        # `?x=v=1` 这类参数也会命中一年 immutable。手工版本号一旦改成别的参数名，
        # 浏览器会把旧文件钉死一年，升级后完全无法失效。改为按参数名精确判断：
        # 必须真的存在名为 v 且非空的参数才下发长缓存。
        version = parse_qs(request.META.get("QUERY_STRING") or "").get("v", [""])[0]
        if version:
            response["Cache-Control"] = (
                f"public, max-age={self.IMMUTABLE_MAX_AGE}, immutable"
            )
        else:
            response["Cache-Control"] = f"public, max-age={self.DEFAULT_MAX_AGE}"
        return response
