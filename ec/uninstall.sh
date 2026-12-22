#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

REMOVE_DATA="${1:-}"
docker compose --env-file docker/.env -f docker/docker-compose.yml down

if [ "$REMOVE_DATA" = "--purge-data" ]; then
  rm -rf server/data server/uploads
  echo "容器已删除，数据目录已清理。"
else
  echo "容器已删除，server/data 和 server/uploads 已保留。使用 ./uninstall.sh --purge-data 可同时清理数据。"
fi
