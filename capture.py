"""Copy beside gateway/ at revision e080fee. Run with disposable test stores and Ollama."""

import asyncio
import json
import os
import secrets
import time
from pathlib import Path

import httpx

from gateway.main import app
from scripts.check import environment

URL = "/v1/chat/completions"
MODEL = "qwen3:4b-instruct"


async def capture(mode, prompt="hi"):
    key = secrets.token_hex(32)
    team = dict(
        name=secrets.token_hex(10),
        keys=[key],
        burst=7 if mode == "rate" else 100,
        refill=0.001,
        budget=255 if mode == "budget" else 10**9,
    )
    real = mode == "stream"
    os.environ.update(
        TEAMS_JSON=json.dumps([team]),
        OLLAMA_MODEL=MODEL,
        OLLAMA_URL="http://127.0.0.1:11434/v1",
        OLLAMA_INPUT="0" if real else "1",
        OLLAMA_OUTPUT="0" if real else "1",
        DEEPSEEK_API_KEY=secrets.token_hex(32) if mode == "failover" else "",
        DEEPSEEK_INPUT="1",
        DEEPSEEK_OUTPUT="1",
        DEEPSEEK_MODEL="mock",
    )
    attempts, chunks = [], []

    async def provider(req):
        if mode == "failover" and req.url.host == "127.0.0.1":
            attempts.append(503)
            return httpx.Response(503)
        attempts.append(200)
        await asyncio.sleep(0.05)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 1},
            },
        )

    async def tap(scope, receive, send):
        async def observe(message):
            body = message.get("body", b"")
            if body.startswith(b"data: ") and b"[DONE]" not in body:
                event = json.loads(body[6:])
                for choice in event["choices"]:
                    token = choice["delta"].get("content")
                    if token:
                        chunks.append([ms(), token])
            await send(message)

        await app(scope, receive, observe)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(provider)) as mock,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=tap),
            base_url="http://test",
            headers={"Authorization": "Bearer " + key},
        ) as client,
    ):
        if not real:
            app.state.client = mock
        start = time.monotonic()

        def ms():
            return round((time.monotonic() - start) * 1000)

        async def one():
            n = len(attempts)
            r = await client.post(
                URL,
                json=dict(
                    messages=[dict(role="user", content=prompt)],
                    max_tokens=120 if real else 1,
                    stream=real,
                ),
            )
            if real:
                assert "[DONE]" in r.text and r.status_code == 200
            return dict(
                ms=ms(),
                status=r.status_code,
                via=r.headers.get("x-provider"),
                **({"upstream": attempts[n:]} if mode == "failover" else {}),
            )

        if mode == "failover":
            rows = [await one() for _ in range(4)]
            assert attempts == [503, 200] * 3 + [200]
        elif real:
            rows = [await one()]
        else:
            rows = await asyncio.gather(*(one() for _ in range(64)))
            assert len(attempts) == (7 if mode == "rate" else 5)
        row = (await client.get("/v1/usage")).json()
        del row["team"]
        assert row["held"] == 0
        return dict(prompt=prompt, rows=rows, ledger=row, chunks=chunks)


async def main():
    for name in ("DATABASE_URL", "REDIS_URL", "LEDGER_SCHEMA", "LOCAL_ENGINE"):
        os.environ.pop(name, None)
    os.environ.update(environment())
    recordings = {}
    for key, prompt in [
        ("gateway", "What does an LLM gateway do? Answer in one short sentence."),
        ("breaker", "Explain a circuit breaker in software in one simple sentence."),
        ("redis", "Why use Redis for rate limiting? Answer in one short sentence."),
    ]:
        recordings[key] = await capture("stream", prompt)
        print(
            key,
            "".join(x[1] for x in recordings[key]["chunks"]),
            recordings[key]["ledger"],
        )
    for mode in ("failover", "rate", "budget"):
        recordings[mode] = await capture(mode)
    Path("traces.json").write_text(json.dumps(recordings, indent=2), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
