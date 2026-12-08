#!/bin/bash
# 定时拉取 OpenHUTB/doc 最新代码
# 文档服务使用 mkdocs serve（livereload 默认开启），检测到文件变化会自动重建页面，无需重启服务
cd "${REPO:-/home/yxkj/open/doc}" || exit 1

before=$(git rev-parse HEAD 2>/dev/null)
git pull --ff-only
after=$(git rev-parse HEAD 2>/dev/null || true)

if [ "$before" = "$after" ]; then
    echo "已是最新：$after"
else
    echo "已更新：$before -> $after"
fi
