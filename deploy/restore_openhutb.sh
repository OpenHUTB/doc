#!/usr/bin/env bash
# OpenHUTB 补件恢复脚本（在服务器上由校内人员执行）
# 前提：/home/yxkj/open/doc 与 open/mkdocs 已恢复；open_restore.tar.gz 已上传
# 用法：bash restore_openhutb.sh [/home/yxkj/open_restore.tar.gz]
# 作用：补 gateway/脚本/单元 -> 检查 18000 -> 启动 api+docs+gateway
# 回滚：sudo systemctl disable --now openhutb-{api,gateway,docs} openhutb-pull.timer
set -euo pipefail

# 恢复包路径（可用第 1 个参数覆盖）；部署根目录
PKG="${1:-/home/yxkj/open_restore.tar.gz}"
BASE=/home/yxkj/open

echo "== 1. 前置检查 =="
# 包、仓库、环境变量、mkdocs 任缺一项就退出
[ -f "$PKG" ] || { echo "缺少 $PKG"; exit 1; }
[ -d "$BASE/doc/upload_server" ] || { echo "缺少 $BASE/doc/upload_server，请先恢复仓库"; exit 1; }
[ -f /etc/openhutb.env ] || { echo "缺少 /etc/openhutb.env"; exit 1; }
[ -x /home/yxkj/miniconda3/envs/mkdocs/bin/mkdocs ] || { echo "mkdocs 环境不存在"; exit 1; }
echo "OK"

echo "== 2. 解包补件（gateway / pull 脚本 / systemd）=="
# 解包到 /home/yxkj，包内 ./open/... 落到 /home/yxkj/open/
tar xzf "$PKG" -C /home/yxkj
# 给自动拉取脚本执行权限，并修正属主
chmod +x "$BASE/pull_and_reload.sh"
chown -R yxkj:yxkj "$BASE"

echo "== 3. 检查 18000 端口（不停止已有进程）=="
# 原逻辑已按用户要求注释：不主动停掉占用 18000 的 mkdocs，也不自动重启
# if pgrep -f "mkdocs serve -a 0.0.0.0:18000" >/dev/null 2>&1; then
#   pkill -f "mkdocs serve -a 0.0.0.0:18000"
#   echo "已停止手工 mkdocs"
# else
#   echo "未发现在跑的 18000 mkdocs"
# fi
# for i in $(seq 1 15); do
#   ss -ltn | grep -q ':18000 ' || break
#   sleep 1
# done
# 现在只检测：被占用就打印占用者并退出，由人工处理
if ss -ltn | grep -q ':18000 '; then
  echo "18000 已被占用，本脚本不会停止该进程。"
  ss -ltnp 2>/dev/null | grep ':18000 ' || true
  exit 1
fi
echo "18000 空闲，继续"

echo "== 4. 安装并启动服务 =="
# 拷贝单元文件：api=18001 回传，docs=18002 页面，gateway=18000 入口
sudo cp "$BASE"/systemd/openhutb-*.service "$BASE"/systemd/openhutb-pull.timer /etc/systemd/system/
# 让 systemd 重新加载单元
sudo systemctl daemon-reload
# enable=开机自启，--now=立即启动
sudo systemctl enable --now openhutb-api.service openhutb-docs.service openhutb-gateway.service openhutb-pull.timer

echo "== 5. 等待并验证 =="
# mkdocs 启动要构建约 10 秒，最多等 80 秒直到页面返回 200
for i in $(seq 1 40); do
  sleep 2
  code=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:18000/score/ || true)
  [ "$code" = "200" ] && break
done

# 四个单元应全为 active
echo "-- 服务状态 --"
systemctl is-active openhutb-api openhutb-docs openhutb-gateway openhutb-pull.timer
# 三个端口都应监听
echo "-- 端口 --"
ss -ltn | grep -E ':1800[0-2]'
# 回传服务健康检查
echo "-- 健康检查 --"
curl -sS http://127.0.0.1:18000/api/health; echo
# 两个页面都应返回 200
echo "-- 页面 --"
curl -s -o /dev/null -w 'score page: %{http_code}\n' http://127.0.0.1:18000/score/
curl -s -o /dev/null -w 'docs  page: %{http_code}\n' http://127.0.0.1:18000/
echo "== 完成 =="
