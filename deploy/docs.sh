#!/usr/bin/env bash
# OpenHUTB 课程文档服务管理脚本
# 用法：bash docs.sh {start|stop|restart|status|logs|pull}
# 说明：
#   start/stop/restart/status/logs 通过 systemd 操作 openhutb-docs 服务，需要 sudo 权限
#   pull 只拉取代码；文档服务已开启 livereload，文件变化后会自动重建页面，不需要重启
set -euo pipefail

SERVICE="${SERVICE:-openhutb-docs}"
REPO="${REPO:-/home/yxkj/open/doc}"
PORT="${PORT:-18002}"

usage() {
    echo "用法：bash $0 {start|stop|restart|status|logs|pull}"
    echo "  start    启动文档服务"
    echo "  stop     停止文档服务"
    echo "  restart  重启文档服务"
    echo "  status   查看服务状态和端口监听"
    echo "  logs     实时查看日志（Ctrl+C 退出）"
    echo "  pull     拉取仓库最新代码（livereload 会自动重建页面）"
}

case "${1:-}" in
    start)
        sudo systemctl start "$SERVICE"
        sudo systemctl --no-pager --lines=0 status "$SERVICE" || true
        ;;
    stop)
        sudo systemctl stop "$SERVICE"
        echo "已停止 $SERVICE"
        ;;
    restart)
        sudo systemctl restart "$SERVICE"
        sleep 1
        sudo systemctl --no-pager --lines=0 status "$SERVICE" || true
        ;;
    status)
        systemctl --no-pager status "$SERVICE" || true
        ss -ltn 2>/dev/null | grep ":$PORT " || echo "端口 $PORT 未监听"
        ;;
    logs)
        journalctl -u "$SERVICE" -n 100 -f
        ;;
    pull)
        cd "$REPO"
        before=$(git rev-parse HEAD 2>/dev/null || true)
        git pull --ff-only
        after=$(git rev-parse HEAD 2>/dev/null || true)
        if [ "$before" = "$after" ]; then
            echo "已是最新：$after"
        else
            echo "已更新：$before -> $after，页面会自动重建"
        fi
        ;;
    *)
        usage
        exit 1
        ;;
esac
