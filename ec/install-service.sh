#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WEB_PORT="${WEB_PORT:-80}"
COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-carbon-web}"

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker 未安装，请先安装 Docker Engine。" >&2
  exit 1
fi
if ! docker compose version >/dev/null 2>&1; then
  echo "Docker Compose v2 不可用，请安装 docker compose 插件。" >&2
  exit 1
fi

mkdir -p "$ROOT_DIR/config" "$ROOT_DIR/server/data" "$ROOT_DIR/server/uploads"
if [[ ! -f "$ROOT_DIR/config/app-config.json" ]]; then
  cp "$ROOT_DIR/config/app-config.json.example" "$ROOT_DIR/config/app-config.json"
fi
python3 - "$ROOT_DIR/config/app-config.json" <<'PY'
import json
import sys
from pathlib import Path

config_path = Path(sys.argv[1])
config = json.loads(config_path.read_text(encoding="utf-8"))
config.setdefault("storage", {})
config["storage"]["data_dir"] = "/app/electric_carbon/server/data"
config["storage"]["uploads_dir"] = "/app/electric_carbon/server/uploads"
config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY
if [[ ! -f "$ROOT_DIR/docker/.env" ]]; then
  cp "$ROOT_DIR/docker/.env.example" "$ROOT_DIR/docker/.env"
fi
sed -i "s/^WEB_PORT=.*/WEB_PORT=${WEB_PORT}/" "$ROOT_DIR/docker/.env"
if ! grep -q '^PIP_INDEX_URL=' "$ROOT_DIR/docker/.env"; then
  echo 'PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple' >> "$ROOT_DIR/docker/.env"
fi
if ! grep -q '^PIP_TRUSTED_HOST=' "$ROOT_DIR/docker/.env"; then
  echo 'PIP_TRUSTED_HOST=pypi.tuna.tsinghua.edu.cn' >> "$ROOT_DIR/docker/.env"
fi

echo "正在构建并启动 Docker 服务，下面会显示详细进度..."
COMPOSE_CMD=(docker compose -p "$COMPOSE_PROJECT_NAME" --env-file "$ROOT_DIR/docker/.env" -f "$ROOT_DIR/docker/docker-compose.yml")
if docker compose build --help 2>/dev/null | grep -q -- '--progress'; then
  "${COMPOSE_CMD[@]}" build --progress plain
else
  "${COMPOSE_CMD[@]}" build
fi
"${COMPOSE_CMD[@]}" up -d

sudo tee /etc/systemd/system/carbon-web.service >/dev/null <<EOF
[Unit]
Description=CARBON web and API service
Requires=docker.service
After=docker.service network-online.target
Wants=network-online.target

[Service]
Type=oneshot
WorkingDirectory=${ROOT_DIR}
ExecStart=/usr/bin/docker compose -p ${COMPOSE_PROJECT_NAME} --env-file ${ROOT_DIR}/docker/.env -f ${ROOT_DIR}/docker/docker-compose.yml up -d
ExecStop=/usr/bin/docker compose -p ${COMPOSE_PROJECT_NAME} --env-file ${ROOT_DIR}/docker/.env -f ${ROOT_DIR}/docker/docker-compose.yml down
RemainAfterExit=yes
TimeoutStartSec=0

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable carbon-web.service
sudo systemctl reset-failed carbon-web.service 2>/dev/null || true
echo "CARBON Web/API 已部署并设置开机自启。"
echo "配置文件：$ROOT_DIR/config/app-config.json"
echo "Web端口：${WEB_PORT}"
echo "Docker Compose 项目名：${COMPOSE_PROJECT_NAME}"
