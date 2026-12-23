#!/usr/bin/env bash
# 安装依赖，在全新的本地演示库中载入三个虚构文档。
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ ! -e .env ]]; then
  umask 077
  sed "s/^POSTGRES_PASSWORD=$/POSTGRES_PASSWORD=$(openssl rand -hex 24)/" .env.example > .env
fi
uv sync --locked --extra dev --extra parse
uv run --no-sync python - <<'PY'
from strataseek.infra.settings import get_settings
s=get_settings()
if (s.embed_backend,s.rerank_backend,s.app_env,s.postgres_host,s.postgres_port,s.postgres_db,s.redis_host,s.redis_port) != ('fake','noop','development','localhost',15433,'strataseek','localhost',16380):
    raise SystemExit("此脚本只适用于默认本地演示配置，请检查 .env 和环境变量。")
PY
docker compose up -d --wait postgres redis
uv run --no-sync alembic upgrade head
for name in travel-guide/observatory.md corp-policy/travel.md internal-notes/onboarding.md; do
  mkdir -p "corpus/$(dirname "$name")"
  if [[ ! -e "corpus/$name" ]]; then cp "examples/$name" "corpus/$name"; fi
done
uv run --no-sync python -m strataseek.scripts.ingest_corpus
docker compose exec -T postgres psql -X -v ON_ERROR_STOP=1 -U strataseek -d strataseek < examples/facts.sql
docker compose up -d --build --wait api
curl -fsS http://127.0.0.1:18000/healthz
echo
echo 'StrataSeek → http://127.0.0.1:18000/web/'
