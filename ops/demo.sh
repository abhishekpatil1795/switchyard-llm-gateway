#!/bin/sh
# Render keeps the ledger in external PostgreSQL. Never start a temporary substitute.
set -eu
: "${DATABASE_URL:?Set the Supabase session pooler URL}"
export REDIS_URL=redis://127.0.0.1:6379
export LEDGER_SCHEMA=switchyard
export PGSSLROOTCERT=/srv/supabase-ca.crt
export PGSSLMODE=verify-full
export OLLAMA_URL=http://127.0.0.1:8081/v1
export OLLAMA_MODEL=SmolLM2-135M-Instruct
export LOCAL_ENGINE=llama.cpp
redis-server --bind 127.0.0.1 --dir /tmp --save "" --daemonize yes
/app/llama-server -m /model.gguf --alias "$OLLAMA_MODEL" --host 127.0.0.1 --port 8081 -c 2048 -np 1 -t 2 --no-webui --log-disable &
curl -sf --retry 15 --retry-delay 1 --retry-connrefused http://127.0.0.1:8081/health
exec .venv/bin/uvicorn gateway.main:app --host 0.0.0.0 --port "${PORT:-10000}" --no-access-log
