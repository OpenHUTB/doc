#!/usr/bin/env bash
# OpenHUTB 补件恢复脚本（在服务器上由校内人员执行）
# 前提：/home/yxkj/open/doc 与 open/mkdocs 已恢复；open_restore.tar.gz 已上传
# 用法：bash restore_openhutb.sh [/home/yxkj/open_restore.tar.gz]
# 作用：停掉手工 mkdocs -> 补 gateway/脚本/单元 -> 启动 api+docs+gateway
# 回滚：sudo systemctl disable --now openhutb-{api,gateway,docs} openhutb-pull.timer
set -euo pipefail

PKG="${1:-/home/yxkj/open_restore.tar.gz}"
BASE=/home/yxkj/open

echo "== 1. 前置检查 =="
[ -f "$PKG" ] || { echo "缺少 $PKG"; exit 1; }
[ -d "$BASE/doc/upload_server" ] || { echo "缺少 $BASE/doc/upload_server，请先恢复仓库"; exit 1; }
[ -f /etc/openhutb.env ] || { echo "缺少 /etc/openhutb.env"; exit 1; }
[ -x /home/yxkj/miniconda3/envs/mkdocs/bin/mkdocs ] || { echo "mkdocs 环境不存在"; exit 1; }
echo "OK"

echo "== 2. 解包补件（gateway / pull 脚本 / systemd）=="
tar xzf "$PKG" -C /home/yxkj
chmod +x "$BASE/pull_and_reload.sh"
chown -R yxkj:yxkj "$BASE"

echo "== 3. 停止手工启动的 mkdocs（占用 18000）=="
if pgrep -f "mkdocs serve -a 0.0.0.0:18000" >/dev/null 2>&1; then
#  pkill -f "mkdocs serve -a 0.0.0.0:18000"
  echo "已停止手工 mkdocs"
else
  echo "未发现在跑的 18000 mkdocs"
fi
for i in $(seq 1 15); do
  ss -ltn | grep -q ':18000 ' || break
  sleep 1
done
ss -ltn | grep -q ':18000 ' && { echo "18000 仍被占用，请先手动排查"; exit 1; }

echo "== 4. 安装并启动服务 =="
sudo cp "$BASE"/systemd/openhutb-*.service "$BASE"/systemd/openhutb-pull.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now openhutb-api.service openhutb-docs.service openhutb-gateway.service openhutb-pull.timer

echo "== 5. 等待并验证 =="
for i in $(seq 1 40); do
  sleep 2
  code=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:18000/score/ || true)
  [ "$code" = "200" ] && break
done

echo "-- 服务状态 --"
systemctl is-active openhutb-api openhutb-docs openhutb-gateway openhutb-pull.timer
echo "-- 端口 --"
ss -ltn | grep -E ':1800[0-2]'
echo "-- 健康检查 --"
curl -sS http://127.0.0.1:18000/api/health; echo
echo "-- 页面 --"
curl -s -o /dev/null -w 'score page: %{http_code}\n' http://127.0.0.1:18000/score/
curl -s -o /dev/null -w 'docs  page: %{http_code}\n' http://127.0.0.1:18000/
echo "== 完成 =="
