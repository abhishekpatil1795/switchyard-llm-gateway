"""Paired loopback HTTP benchmark. Run with python -m scripts.load."""

import argparse
import asyncio
import json
import math
import secrets
import subprocess
import sys
import time
from contextlib import ExitStack

import httpx
from fastapi import FastAPI

from scripts.check import environment

mock = FastAPI()


@mock.post("/v1/chat/completions")
async def answer():
    return {
        "choices": [{"message": {"content": "test"}}],
        "usage": {"prompt_tokens": 6, "completion_tokens": 1},
    }


def server(stack, module, port, env):
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            module,
            "--port",
            str(port),
            "--no-access-log",
        ],
        env=env,
        stdout=subprocess.DEVNULL,
    )
    stack.callback(proc.wait, 10)
    stack.callback(proc.terminate)
    base = f"http://127.0.0.1:{port}"
    for _ in range(120):
        if proc.poll() is not None:
            raise RuntimeError("server failed")
        try:
            if httpx.get(base + "/openapi.json", trust_env=False).is_success:
                return base + "/v1/chat/completions"
        except httpx.TransportError:
            time.sleep(0.1)
    raise TimeoutError


async def run(n, workers):
    env = environment()
    key = secrets.token_hex()
    team = dict(
        name=secrets.token_hex(10), keys=[key], burst=10000, refill=1000, budget=10**12
    )
    env.update(
        TEAMS_JSON=json.dumps([team]),
        OLLAMA_URL="http://127.0.0.1:18081/v1",
        DEEPSEEK_API_KEY="",
        OLLAMA_INPUT="1",
        OLLAMA_OUTPUT="1",
    )
    with ExitStack() as stack:
        direct = server(stack, "scripts.load:mock", 18081, env)
        gateway = server(stack, "gateway.main:app", 18082, env)
        async with httpx.AsyncClient(trust_env=False, timeout=15) as c:

            async def timed(url):
                start = time.perf_counter_ns()
                headers = {"Authorization": "Bearer " + key} if url == gateway else {}
                response = await c.post(
                    url,
                    json={"messages": [{"role": "user", "content": "hello"}]},
                    headers=headers,
                )
                response.raise_for_status()
                assert response.json()["choices"][0]["message"]["content"] == "test"
                return (time.perf_counter_ns() - start) / 1e6

            async def pair(i):
                if i % 2:
                    d, g = await timed(direct), await timed(gateway)
                else:
                    g, d = await timed(gateway), await timed(direct)
                return d, g, g - d

            async def batch(count):
                sem = asyncio.Semaphore(workers)

                async def one(i):
                    async with sem:
                        return await pair(i)

                return await asyncio.gather(*(one(i) for i in range(count)))

            await batch(20)
            start = time.monotonic()
            samples = await batch(n)
            elapsed = time.monotonic() - start
            report = dict(pairs=n, concurrency=workers, seconds=round(elapsed, 3))
            for name, col in zip(
                ("direct_ms", "gateway_ms", "paired_overhead_ms"), zip(*samples)
            ):
                report[name] = {
                    f"p{q}": round(sorted(col)[math.ceil(n * q / 100) - 1], 3)
                    for q in (50, 95, 99)
                }
            print(json.dumps(report, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("-n", type=int, default=500)
    parser.add_argument("-c", type=int, default=8)
    args = parser.parse_args()
    asyncio.run(run(args.n, args.c))
