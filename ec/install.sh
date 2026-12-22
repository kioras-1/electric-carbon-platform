#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker 未安装，请先安装 Docker Engine 或 Docker Desktop。"
  exit 1
fi

if docker compose version >/dev/null 2>&1; then
  COMPOSE=(docker compose --env-file docker/.env -f docker/docker-compose.yml)
else
  echo "Docker Compose v2 不可用，请安装 docker compose 插件。"
  exit 1
fi

mkdir -p config server/data server/uploads
if [ ! -f config/app-config.json ]; then
  cp config/app-config.json.example config/app-config.json
fi
if [ ! -f docker/.env ]; then
  cp docker/.env.example docker/.env
fi

set -a
. docker/.env
set +a

if command -v systemctl >/dev/null 2>&1; then
  sudo systemctl enable --now docker >/dev/null 2>&1 || true
fi

detect_lan_ip() {
  if command -v ip >/dev/null 2>&1; then
    ip route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -n 1
  elif command -v hostname >/dev/null 2>&1; then
    hostname -I 2>/dev/null | tr ' ' '\n' | grep -Ev '^(127\.|172\.)' | head -n 1
  fi
}

LAN_IP="${LAN_IP:-$(detect_lan_ip || true)}"

"${COMPOSE[@]}" build
"${COMPOSE[@]}" up -d

WEB_HOST="${LAN_IP:-${SERVER_NAME:-localhost}}"
WEB_ORIGIN="http://${WEB_HOST}"
if [ "${WEB_PORT:-80}" != "80" ]; then
  WEB_ORIGIN="${WEB_ORIGIN}:${WEB_PORT}"
fi

echo "电碳系统已启动："
echo "Web入口：${WEB_ORIGIN}"
echo "API入口：${WEB_ORIGIN}/api/"
if [ -n "${LAN_IP:-}" ]; then
  echo "局域网IP：${LAN_IP}"
else
  echo "未能自动识别局域网 IP。请手动确认部署机局域网 IP 后访问 http://<局域网IP>/"
fi
