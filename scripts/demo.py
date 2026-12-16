"""Run from the repository root. Set GATEWAY_KEY for remote deployments."""

import json
import os
from pathlib import Path

import httpx

base = os.getenv("GATEWAY_URL", "http://127.0.0.1:8000")
key = os.getenv("GATEWAY_KEY")
if not key:
    if base != "http://127.0.0.1:8000":
        raise SystemExit("Set GATEWAY_KEY for a remote gateway")
    raw = next(
        x.split("=", 1)[1]
        for x in Path(".env").read_text().splitlines()
        if x.startswith("TEAMS_JSON=")
    )
    key = json.loads(raw.strip("'"))[0]["keys"][0]
with httpx.Client(
    base_url=base,
    headers={"Authorization": "Bearer " + key},
    timeout=120,
    trust_env=False,
) as c:
    payload = {
        "messages": [{"role": "user", "content": "What is the capital of France?"}],
        "max_tokens": 32,
    }
    for stream in (False, True):
        with c.stream(
            "POST", "/v1/chat/completions", json={**payload, "stream": stream}
        ) as r:
            r.raise_for_status()
            print(r.headers["x-provider"], "stream" if stream else "standard")
            if not stream:
                r.read()
                print(r.json()["choices"][0]["message"]["content"])
                continue
            for line in r.iter_lines():
                if line == "data: [DONE]":
                    print()
                    break
                if line.startswith("data: "):
                    event = json.loads(line[6:])
                    for choice in event["choices"]:
                        print(choice["delta"].get("content") or "", end="", flush=True)
            else:
                raise RuntimeError("stream interrupted")
    print(c.get("/v1/usage").raise_for_status().json())
