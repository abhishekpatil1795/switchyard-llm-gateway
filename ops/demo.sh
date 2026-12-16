#!/bin/sh
# Standalone free demo. All data is ephemeral and bound to loopback.
set -eu
export PATH="$(pg_config --bindir):$PATH"
export PGDATA=/tmp/switchyard
export REDIS_URL=redis://127.0.0.1:6379
export DATABASE_URL=postgresql:///postgres?host=/tmp
export OLLAMA_URL=http://127.0.0.1:8081/v1
export OLLAMA_MODEL=SmolLM2-135M-Instruct
export LOCAL_ENGINE=llama.cpp
if [ ! -f "$PGDATA/PG_VERSION" ]; then
  initdb --auth-local=peer --auth-host=reject --no-locale -E UTF8 >/dev/null
fi
pg_ctl -o "-k /tmp -h '' -c shared_buffers=12MB -c max_connections=24" -w start
redis-server --bind 127.0.0.1 --dir /tmp --save "" --daemonize yes
/app/llama-server -m /model.gguf --alias "$OLLAMA_MODEL" --host 127.0.0.1 --port 8081 -c 2048 -np 1 -t 2 --no-webui --log-disable &
curl -sf --retry 15 --retry-delay 1 --retry-connrefused http://127.0.0.1:8081/health
exec .venv/bin/uvicorn gateway.main:app --host 0.0.0.0 --port "${PORT:-10000}" --no-access-log
