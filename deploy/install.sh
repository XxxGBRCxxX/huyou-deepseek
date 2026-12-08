#!/usr/bin/env bash
# 狐友运营包 · 服务器安装脚本（Debian/Ubuntu，root 或 sudo 执行）
#   用法： sudo bash deploy/install.sh [安装目录，默认 /opt/huyou]
# 它做的事：建 venv → 装 Pillow → 建 logs/data → 装 systemd 两个服务 → 启动面板
# 注意：不会替你放 session.json（登录态单独上传，见 README-DEPLOY.md）
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST="${1:-/opt/huyou}"

echo "[1/5] 目录：$DEST"
mkdir -p "$DEST"
if [ "$SRC" != "$DEST" ]; then
  cp -a "$SRC"/. "$DEST"/
fi
mkdir -p "$DEST/logs" "$DEST/data/reports"

echo "[2/5] Python 环境"
command -v python3 >/dev/null || { echo "缺 python3，先 apt install python3 python3-venv"; exit 1; }
python3 -m venv "$DEST/.venv"
"$DEST/.venv/bin/pip" install --quiet --upgrade pip
"$DEST/.venv/bin/pip" install --quiet -r "$DEST/requirements.txt"

echo "[3/5] 登录态检查"
if [ ! -s "$DEST/core/session.json" ]; then
  echo "  ！core/session.json 还没有：先把本机的 core/session.json 传上来（scp），否则写接口会 40110"
fi

echo "[4/5] systemd"
if command -v systemctl >/dev/null; then
  cp "$DEST/deploy/huyou-webui.service" /etc/systemd/system/
  cp "$DEST/deploy/huyou-ops.service" /etc/systemd/system/
  systemctl daemon-reload
  systemctl enable --now huyou-webui.service
  if [ -s "$DEST/core/session.json" ]; then
    systemctl enable --now huyou-ops.service
  else
    echo "  运营服务已安装但没启动（缺 session.json）：传完登录态再 systemctl start huyou-ops"
  fi
else
  echo "  没有 systemctl：手动跑 nohup .venv/bin/python core/scheduler.py --loop &"
fi

echo "[5/5] 自检（离线，不联网）"
"$DEST/.venv/bin/python" "$DEST/core/selftest.py" | tail -3

cat <<'EOF'

完成。检查命令：
  systemctl status huyou-ops --no-pager
  tail -f /opt/huyou/logs/ops.log
  /opt/huyou/.venv/bin/python /opt/huyou/core/scheduler.py --check
面板只监听 127.0.0.1:8899，从本机用 SSH 隧道看：
  ssh -L 8899:127.0.0.1:8899 你的用户@服务器
EOF
