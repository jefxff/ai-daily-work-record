"""认证视图：登录、登出、注册。

用户/角色/会话/日志等管理视图位于 views_admin.py。
"""

import time
from urllib.parse import urlparse

from django.contrib.auth import authenticate, login as auth_login, logout as auth_logout
from django.contrib.auth.models import User
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from .forms import LoginForm, RegisterForm
from .models import LoginLog, UserProfile, derive_password_fingerprint

# 登录页品牌栏展示用：与 CHANGELOG.md 最新版本号同步维护
SYS_VERSION = "v2.3.2"
from .security import (
    clear_failures, client_ip, get_failure_count, is_locked,
    record_failure, record_register, register_throttled,
)


def _log(request, *, user, username, success, reason="", login_type=LoginLog.LoginType.LOGIN):
    LoginLog.objects.create(
        user=user if (user and user.pk) else None,
        username=username or "",
        ip=client_ip(request),
        user_agent=(request.META.get("HTTP_USER_AGENT") or "")[:400],
        login_type=login_type,
        success=success,
        reason=reason,
    )


def _safe_next(next_url):
    """仅允许同源相对路径，防开放重定向。

    审查 Q-05：原先只拒 ``scheme``/``netloc`` 与 ``//`` 开头。但浏览器会把
    反斜杠当路径分隔符归一化，``/\\evil.com`` 能通过校验、跳到浏览器侧变成
    ``//evil.com`` 的协议相对地址，从而跳去外站。这里显式拒绝反斜杠与控制字符。
    """
    if not next_url:
        return "/"
    # 反斜杠会被浏览器归一化成 "/"；控制字符（\r\n\t 等）可用于拆分 Location 头
    if "\\" in next_url or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in next_url):
        return "/"
    parsed = urlparse(next_url)
    if parsed.scheme or parsed.netloc:
        return "/"
    if not next_url.startswith("/") or next_url.startswith("//"):
        return "/"
    return next_url


@require_http_methods(["GET", "POST"])
def login_view(request):
    if request.user.is_authenticated:
        return redirect("/")
    form = LoginForm()
    error_msg = ""
    if request.method == "POST":
        form = LoginForm(request.POST)
        if form.is_valid():
            username = form.cleaned_data["username"].strip()
            password = form.cleaned_data["password"]
            ip = client_ip(request)

            locked, _left = is_locked(ip, username)
            if locked:
                error_msg = "登录失败次数过多，账号已锁定 15 分钟，请稍后再试或联系管理员。"
                _log(request, user=None, username=username, success=False,
                     reason="账号锁定中", login_type=LoginLog.LoginType.LOGIN)
            else:
                user = authenticate(request, username=username, password=password)
                if user is not None:
                    clear_failures(ip, username)
                    auth_login(request, user)
                    # 「记住我」：勾选＝沿用 SESSION_COOKIE_AGE（现状不变）；
                    # 不勾＝会话 Cookie，关掉浏览器即失效（set_expiry(0)）。
                    if request.POST.get("remember") != "on":
                        request.session.set_expiry(0)
                    # 会话指纹：用于改密/管理员重置后令其它会话失效；记录登录元信息
                    # 存派生指纹而非 user.password 原文（见 models.derive_password_fingerprint）
                    request.session["_pwd"] = derive_password_fingerprint(user.password)
                    from django.utils.timezone import now
                    request.session["login_ts"] = now().isoformat()
                    request.session["login_ip"] = ip
                    request.session["login_ua"] = (request.META.get("HTTP_USER_AGENT") or "")[:300]
                    _log(request, user=user, username=username, success=True)
                    return redirect(_safe_next(request.GET.get("next") or request.POST.get("next")))

                # 统一错误文案——不暴露账号是否存在、是否待审核/已停用（防用户名枚举）
                error_msg = "用户名或密码不正确。"
                reason = "用户名或密码错误"

                # 先记账再延迟：避免 sleep 期间并发请求重复尝试绕过计数。
                record_failure(ip, username)
                # 固定 0.3s 延迟（审计 P3-5）：原有 (count-2)*2 秒在 5 次后可达 6s，
                # 既占用 worker 又无额外收益；防爆破主要依赖 5 次 / 15 分钟锁定。
                count = get_failure_count(ip, username)
                if count >= 3:
                    time.sleep(0.3)
                _log(request, user=None, username=username, success=False, reason=reason)

    return render(
        request,
        "accounts/login.html",
        {
            "form": form,
            "error_msg": error_msg,
            "next_url": request.GET.get("next", "/"),
            "env_label": _env_label(request),
            "sys_version": SYS_VERSION,
        },
    )


def _env_label(request):
    """环境标识：让登录的人知道自己在哪套环境上操作，避免把生产当测试。

    优先级：环境变量 ADW_ENV_LABEL（部署时显式声明）→ 本机回环地址 → DEBUG 判定。
    本机判定放前面：调试实例常以 DJANGO_DEBUG=0 启动，只看 DEBUG 会把本机标成生产。
    """
    import os

    from django.conf import settings

    label = (os.environ.get("ADW_ENV_LABEL") or "").strip()
    if label:
        return label
    host = (request.get_host() or "").split(":")[0]
    if host in ("127.0.0.1", "localhost", "0.0.0.0"):
        return "本地环境"
    return "开发环境" if settings.DEBUG else "生产环境"


@require_http_methods(["POST"])
def logout_view(request):
    user = request.user if request.user.is_authenticated else None
    if user is not None:
        _log(request, user=user, username=user.username, success=True,
             reason="用户登出", login_type=LoginLog.LoginType.LOGOUT)
    auth_logout(request)
    return redirect("/accounts/login/")


@require_http_methods(["GET", "POST"])
def register_view(request):
    if request.user.is_authenticated:
        return redirect("/")
    submitted = False
    ip = client_ip(request)
    if request.method == "POST":
        # L7：注册限流——同一 IP 每小时最多 5 次提交，防刷号
        throttled, _used = register_throttled(ip)
        if throttled:
            form = RegisterForm()
            return render(request, "accounts/register.html", {
                "form": form,
                "submitted": False,
                "throttle_error": "提交过于频繁，请一小时后再试。",
            }, status=429)
        record_register(ip)
        form = RegisterForm(request.POST)
        if form.is_valid():
            data = form.cleaned_data
            user = User.objects.create_user(
                username=data["username"], password=data["password"], is_active=False
            )
            UserProfile.objects.create(
                user=user,
                real_name=data.get("real_name", ""),
                department=data.get("department", ""),
                position=data.get("position", ""),
            )
            _log(request, user=user, username=data["username"], success=True,
                 reason="新用户注册申请，等待管理员审核", login_type=LoginLog.LoginType.REGISTER)
            submitted = True
            form = RegisterForm()
    else:
        form = RegisterForm()
    return render(request, "accounts/register.html", {
        "form": form,
        "submitted": submitted,
        "env_label": _env_label(request),
        "sys_version": SYS_VERSION,
    })
