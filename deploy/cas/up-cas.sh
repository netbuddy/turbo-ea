#!/usr/bin/env bash
# 启用 CAS wrapper：官方 docker-compose.yml 不动，只叠加 deploy/cas 的 override。
set -euo pipefail
cd "$(dirname "$0")/../.."

ENV_FILE="${CAS_ENV_FILE:-deploy/cas/config/cas.env}"
if [ ! -f "$ENV_FILE" ]; then
  echo "missing $ENV_FILE; copy deploy/cas/config/cas.env.example and fill production values" >&2
  exit 1
fi

set -a
. "$ENV_FILE"
set +a

docker compose \
  -f docker-compose.yml \
  -f deploy/cas/config/docker-compose.cas.yml \
  up -d backend frontend

docker compose ps backend frontend
