#!/bin/bash

# AI Daily Work Record - 启动脚本
# 使用方法: ./start.sh

# 设置颜色
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

echo -e "${GREEN}=== AI Daily Work Record 启动脚本 ===${NC}"

# 检查 Python
if ! command -v python3 &> /dev/null; then
    echo -e "${YELLOW}安装 Python...${NC}"
    apt update && apt install -y python3 python3-pip
fi

# 安装依赖
echo -e "${YELLOW}安装依赖...${NC}"
pip install -r requirements.txt

# 收集静态文件（审查 H4：DEBUG=0 下由 STATIC_ROOT 提供 /static/，必须先收集）
echo -e "${YELLOW}收集静态文件...${NC}"
python manage.py collectstatic --noinput --clear

# 迁移数据库（首次运行）
echo -e "${YELLOW}检查数据库...${NC}"
python manage.py migrate --run-syncdb

# 建缓存表（审查 P0-17）：CACHES['default'] 用 DatabaseCache，表不存在时
# 登录失败计数与 DRF 限流写缓存会抛 "no such table"，登录接口直接 500。
# 该命令幂等，每次启动执行无副作用。
echo -e "${YELLOW}检查缓存表...${NC}"
python manage.py createcachetable

# 启动服务器
echo -e "${GREEN}启动 Django 服务...${NC}"
echo -e "访问地址: http://localhost:8000"
echo -e "API地址: http://localhost:8000/api"
echo -e ""
echo -e "按 Ctrl+C 停止服务"

# settings.py 默认 DEBUG=0（安全默认值）。启动脚本走生产模式，显式列出可访问主机。
# _detect_allowed_hosts() 会自动探测当前机器的内网 IP 追加进来，DHCP 换 IP 无需改配置；
# 这里只追加对外域名（生产模式禁止 '*'，见 settings.py）。
export DJANGO_DEBUG=0
export DJANGO_ALLOWED_HOSTS="localhost,127.0.0.1,gl.fmvsemi.com"

# 前置 HTTPS 反向代理（gl.fmvsemi.com → nginx/Tengine → 本机 8000）：
# 让 Django 依据 X-Forwarded-Proto 判定 is_secure，并信任该域名发起的 Origin。
# 刻意不设 DJANGO_HTTPS_ONLY=1：它会开启 SECURE_SSL_REDIRECT 与 Secure Cookie，
# 导致「局域网 http://IP:8000」直连的登录态失效。
export DJANGO_BEHIND_HTTPS_PROXY=1
export DJANGO_CSRF_TRUSTED_ORIGINS="https://gl.fmvsemi.com"

# 独立调度进程：定时任务扫描 + 通知发送 worker。
# 调度已与 web 进程解耦，DJANGO_DEBUG 不再影响定时任务是否执行。
mkdir -p logs
python manage.py run_scheduler >> logs/scheduler.out 2>&1 &
SCHEDULER_PID=$!
trap 'kill "$SCHEDULER_PID" 2>/dev/null' EXIT INT TERM

python manage.py runserver 0.0.0.0:8000 --noreload