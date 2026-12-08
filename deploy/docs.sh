#!/usr/bin/env bash
# OpenHUTB 课程文档服务管理脚本
# 用法：bash docs.sh {start|stop|restart|status|logs|pull}
# 说明：
#   start/stop/restart/status/logs 通过 systemd 操作 openhutb-docs 服务，需要 sudo 权限
#   pull 只拉取代码；文档服务已开启 livereload，文件变化后会自动重建页面，不需要重启
set -euo pipefail

# 脚本所在目录，用于推导默认仓库位置（不写死绝对路径，换目录部署也能用）
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# 以下变量可用环境变量覆盖，便于测试或在其他机器上使用
SERVICE="${SERVICE:-openhutb-docs}"   # systemd 服务名
REPO="${REPO:-$BASE_DIR/doc}"         # 文档仓库目录，默认与脚本同级的 doc/
PORT="${PORT:-18002}"                 # mkdocs 本地监听端口

# 参数缺失或错误时打印用法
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
        # 启动服务并显示一行状态（--lines=0 只看当前状态，不打印历史日志）
        sudo systemctl start "$SERVICE"
        sudo systemctl --no-pager --lines=0 status "$SERVICE" || true
        ;;
    stop)
        # 停止服务
        sudo systemctl stop "$SERVICE"
        echo "已停止 $SERVICE"
        ;;
    restart)
        # 重启服务；等待 1 秒让 mkdocs 开始监听，再显示状态
        sudo systemctl restart "$SERVICE"
        sleep 1
        sudo systemctl --no-pager --lines=0 status "$SERVICE" || true
        ;;
    status)
        # 查看 systemd 状态（不需要 sudo）
        systemctl --no-pager status "$SERVICE" || true
        # 检查 mkdocs 端口是否在监听
        ss -ltn 2>/dev/null | grep ":$PORT " || echo "端口 $PORT 未监听"
        ;;
    logs)
        # 查看最近 100 行日志并持续跟踪，Ctrl+C 退出
        journalctl -u "$SERVICE" -n 100 -f
        ;;
    pull)
        # 进入仓库目录；拉取前后各取一次 HEAD，用于判断是否有更新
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
        # 未知参数：打印用法并以非 0 退出
        usage
        exit 1
        ;;
esac
