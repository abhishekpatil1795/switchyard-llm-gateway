# Switchyard interactive demo

[Open the demo](https://abhishekpatil1795.github.io/switchyard-llm-gateway/) · [Gateway source](https://github.com/abhishekpatil1795/switchyard-llm-gateway/tree/e080feed39b45665d8d8ce29499869e706c14c9a)

This branch contains a static, browser-only replay. Select streaming, failover, rate limiting or team budget. The JSON panel shows the data behind the selected recording. Timing in the animation is adjusted for readability. The recorded millisecond values are wall-clock offsets from the start of each scenario.

## Reproduce the recordings

In a clean checkout of gateway revision `e080fee`, copy this branch's `capture.py` into the repository root. Install Ollama and uv, then run the following on a machine with Docker Compose and the local Ollama service.

```sh
uv sync --locked
uv run python scripts/bootstrap.py
docker compose -f compose.test.yaml up -d --wait
ollama pull qwen3:4b-instruct
uv run python capture.py
docker compose -f compose.test.yaml down
```

Review `traces.json` before publishing. The three streaming examples use a real local model. Output and timing will vary with hardware and warm-up. The other scenarios run the gateway with real Redis and PostgreSQL and an HTTPX mock transport. No external model key is needed. The p95 snapshot links to the separate paired benchmark in the gateway repository.

To preview the site, run `python -m http.server 8080 --bind 127.0.0.1` in this branch and open http://127.0.0.1:8080.
