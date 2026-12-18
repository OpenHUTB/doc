#!/bin/bash
# 定时拉取 OpenHUTB/doc 最新代码（由 openhutb-pull.timer 每分钟触发）
# 文档服务使用 mkdocs serve（livereload 默认开启），检测到文件变化会自动重建页面，无需重启服务
# 脚本所在目录，用于推导默认仓库位置（不写死绝对路径，换目录部署也能用）
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="${REPO:-$BASE_DIR/doc}"
cd "$REPO" || exit 1

# 记录拉取前的提交号，用于判断本次是否有更新
before=$(git rev-parse HEAD 2>/dev/null)
# 只做快进拉取；失败时输出错误并以非 0 退出，避免误报“已是最新”
if ! git pull --ff-only; then
    echo "拉取失败，请检查网络或仓库状态" >&2
    exit 1
fi
# 记录拉取后的提交号
after=$(git rev-parse HEAD 2>/dev/null || true)

if [ "$before" = "$after" ]; then
    echo "已是最新：$after"
else
    echo "已更新：$before -> $after"
fi
