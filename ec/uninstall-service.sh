#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PURGE_DATA="${1:-}"
COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-carbon-web}"

sudo systemctl disable --now carbon-web.service 2>/dev/null || true
sudo rm -f /etc/systemd/system/carbon-web.service
sudo systemctl daemon-reload
docker compose -p "$COMPOSE_PROJECT_NAME" --env-file "$ROOT_DIR/docker/.env" -f "$ROOT_DIR/docker/docker-compose.yml" down 2>/dev/null || true

if [[ "$PURGE_DATA" == "--purge-data" ]]; then
  rm -rf "$ROOT_DIR/server/data" "$ROOT_DIR/server/uploads"
  echo "CARBON Web/API 已卸载，数据已清理。"
else
  echo "CARBON Web/API 已卸载，数据已保留。"
fi
