#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"
if [ ! -f docker/.env ]; then
  cp docker/.env.example docker/.env
fi
docker compose --env-file docker/.env -f docker/docker-compose.yml up -d
