![Switchyard gateway](docs/switchyard.svg)

[![Verify](https://github.com/abhishekpatil1795/switchyard-llm-gateway/actions/workflows/verify.yml/badge.svg)](https://github.com/abhishekpatil1795/switchyard-llm-gateway/actions/workflows/verify.yml)
![Python](https://img.shields.io/badge/Python-3.13%2B-3776AB)
![FastAPI](https://img.shields.io/badge/FastAPI-009688)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-17-4169E1)
![Redis](https://img.shields.io/badge/Redis-7-C6302B)

**One chat endpoint for teams sharing model capacity.** Switchyard runs Ollama locally, applies rate and spend limits before generation, and can route a failed request to DeepSeek. Streaming clients receive server-sent events.

[Live API docs](https://switchyard-llm-gateway.onrender.com/docs) · [Deployment](docs/deploy.md) · [Benchmarks](#measured-results) · [Test cases](tests/test_gateway.py)

> The free hosted demo runs a small SmolLM2 model with llama.cpp. Chat requires a private bearer key. Supabase PostgreSQL keeps team spending and token totals across Render restarts. The demo can sleep, and its local Redis rate buckets reset on restart.

## Start locally

Install Docker Compose, Python 3.13 and [uv](https://docs.astral.sh/uv/). Run from the repository root.

```sh
uv sync --locked
uv run python scripts/bootstrap.py
docker compose up -d --build
docker compose exec ollama ollama pull qwen2.5:0.5b
uv run python scripts/demo.py
```

Bootstrap creates an ignored `.env` once. The demo reads the local key, sends the same question twice, prints streaming deltas and fetches the team ledger. No paid key is needed. Stop with `docker compose down` to preserve database and model volumes.

| Local service | What to inspect |
| --- | --- |
| [API docs](http://localhost:8000/docs) | Request schema and routes |
| [Prometheus](http://localhost:9090/targets) | Scrape health every five seconds |
| [Grafana](http://localhost:3000/d/switchyard) | Requests, latency, routing, tokens, cost and errors. Sign in as `admin` with `GRAFANA_PASSWORD` |

## Measured results

| Scenario | Observed result |
| --- | --- |
| 64 simultaneous requests, burst 7 | **7 admitted** · 57 rate limited |
| 64 simultaneous requests, 255 nUSD budget, 51 nUSD each | **5 admitted** · 59 rejected · 0 held after completion |
| Primary timeout, 503 or invalid JSON | **4/4 served by fallback** per case · primary skipped on request four |
| Gateway restarted after spending the full 51 nUSD budget | **51 tokens retained** · next request rejected with 402 |
| Stream interrupted after the first event | **No replay** · error event on upstream truncation |
| 500 paired calls at concurrency 8 | **28.921 ms p95 added latency** |

The concurrency tests use real PostgreSQL and Redis with a delayed mock transport. The refill is 0.001 requests/s, so a new token takes 1,000 seconds. The [load test](scripts/load.py) runs two separate Uvicorn processes on Windows with Docker Desktop storage services. Each pair measures direct and proxied HTTP calls to the same zero-delay mock, alternating order after 20 warm-up pairs. Values below are nearest-rank percentiles in milliseconds from [one local run](load.json).

| Path | p50 | p95 | p99 |
| --- | ---: | ---: | ---: |
| Direct | 7.160 | 18.293 | 23.824 |
| Gateway | 26.906 | 36.397 | 40.996 |
| Gateway minus direct, per pair | 19.378 | 28.921 | 32.987 |

The paired difference includes local scheduling and networking noise. It estimates added non-streaming latency for this setup. It does not predict hosted throughput or model generation time.

### Reproduce

Run bootstrap first. Use a clean shell without production `DATABASE_URL` or `REDIS_URL` overrides. Test containers use separate loopback ports and disposable storage.

```sh
docker compose -f compose.test.yaml up -d --wait
uv run python scripts/check.py
uv run python -m scripts.load -n 500 -c 8
docker compose -f compose.test.yaml down
```

## Request path

```mermaid
flowchart LR
    C[Client] --> A[FastAPI · key and schema]
    A --> R{Redis bucket}
    R -->|available| B{Postgres budget}
    B -->|reserved| P[Provider router]
    P --> L[Ollama]
    P -. eligible failure .-> D[DeepSeek]
    P --> S[Settle usage]
    S --> B
    M[Prometheus] -->|scrape| A
    G[Grafana] --> M
```

1. A bearer key maps to one team. All keys on the team share a Redis bucket and a PostgreSQL account. A Lua script uses Redis time and atomically refills and consumes one request token.
2. A conditional SQL update reserves the largest estimated charge across enabled providers. The row lock ends before inference. Other requests see the hold. Rate tokens remain consumed on budget rejection.
3. Each provider gets one attempt. Three consecutive failures open its circuit for 30 seconds. One recovery probe can enter. The first valid stream event commits the route, which prevents replaying partial answers.
4. Settlement releases the hold and records provider counts and cost. Non-streaming settlement precedes the response. Streams settle on cleanup, so an immediate usage read can still show a hold.

### API

Set `GATEWAY_KEY` securely in your environment. Use `stream: true` for SSE. A successful stream ends with `data: [DONE]`. Treat premature EOF or an error event as incomplete.

```sh
curl -N http://localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer $GATEWAY_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"auto","messages":[{"role":"user","content":"Explain token buckets."}],"stream":true,"max_tokens":128}'
```

| Endpoint or status | Meaning |
| --- | --- |
| `POST /v1/chat/completions` | Text only. Response headers include `X-Provider` and `X-Request-ID` on success |
| `GET /v1/usage` | Authenticated team budget, held funds, spending, reported cost and tokens |
| `GET /ready` · `GET /metrics` | Storage readiness and Prometheus exposition |
| 401 · 402 · 429 | Invalid key · insufficient available budget · bucket empty with `Retry-After` |
| 413 · 422 · 503 | Prompt too large · invalid schema · storage or provider unavailable |

## Trade-offs and known limitations

- **Budget units.** One billion nano-US dollars (nUSD) equals one dollar. A hold estimates input at UTF-8 bytes plus 16 tokens per message and 32 fixed tokens, then adds the maximum output charge. This can reject requests that would fit at actual usage. Team budgets are cumulative.
- **Accounting.** Reported cost uses configured flat rates. A charge cannot exceed its hold. Unexpected overages are visible in reported cost and metrics. Missing usage after route selection consumes the hold. Failed attempts without a selected response release funds but could incur upstream charges. The internal cap cannot guarantee a provider invoice ceiling.
- **Failure handling.** All upstream HTTP errors can trigger fallback, including client errors. A failed settlement or process crash can leave a pending hold. See [recovery](docs/deploy.md#operations). Breaker state and counters are process-local. Redis loss resets bursts.
- **Scope.** No tool calls, multimodal inputs, dynamic key management or automatic billing resets. The hosted model has a 2,048-token context and limited reasoning quality. The Compose stack keeps monitoring local. External fallback sends the prompt off the machine and requires explicit configuration.

Implementation references include [Ollama compatibility](https://docs.ollama.com/), [DeepSeek chat](https://api-docs.deepseek.com/api/create-chat-completion), [HTTPX streams](https://www.python-httpx.org/async/), [FastAPI responses](https://fastapi.tiangolo.com/advanced/custom-response/), [Redis scripting](https://redis.io/docs/latest/develop/programmability/eval-intro/), [asyncpg](https://magicstack.github.io/asyncpg/current/usage.html) and [Grafana provisioning](https://grafana.com/docs/grafana/latest/administration/provisioning/).
