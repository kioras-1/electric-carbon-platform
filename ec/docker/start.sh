#!/bin/sh
set -e
SERVER_PORT=${SERVER_PORT:-18082}
CLIENT_PORT=${CLIENT_PORT:-13729}
export SERVER_PORT CLIENT_PORT
python /app/electric_carbon/server/app.py &
BACK_PID=$!
(cd /app/electric_carbon/client && exec python -m http.server ${CLIENT_PORT}) &
FRONT_PID=$!
trap 'kill ${BACK_PID} ${FRONT_PID} 2>/dev/null || true; wait ${BACK_PID} 2>/dev/null || true; exit 0' INT TERM
wait ${BACK_PID}
