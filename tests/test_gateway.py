import asyncio
import json
import secrets
from collections import Counter

import httpx
import pytest
import pytest_asyncio

from gateway.main import app

URL = "/v1/chat/completions"
BODY = {"messages": [{"role": "user", "content": "hi"}], "max_tokens": 1}
USAGE = {"prompt_tokens": 50, "completion_tokens": 1}
OK = {"choices": [{"message": {"content": "ok"}}], "usage": USAGE}
FRAME = 'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n'
END = "data: " + json.dumps({"choices": [], "usage": USAGE}) + "\n\ndata: [DONE]\n\n"


def success(req):
    return httpx.Response(200, json=OK)


@pytest_asyncio.fixture
async def setup(monkeypatch):
    key = secrets.token_hex(24)
    team = secrets.token_hex(12)
    sibling, other = secrets.token_hex(24), secrets.token_hex(24)
    monkeypatch.setenv("DEEPSEEK_API_KEY", secrets.token_hex())
    monkeypatch.setenv("DEEPSEEK_MODEL", "mock")
    for provider in ("DEEPSEEK", "OLLAMA"):
        for kind in ("INPUT", "OUTPUT"):
            monkeypatch.setenv(provider + "_" + kind, "1")

    async def start(handler=success, burst=200, budget=1000000):
        monkeypatch.setenv(
            "TEAMS_JSON",
            json.dumps(
                [
                    dict(
                        name=team,
                        keys=[key, sibling],
                        burst=burst,
                        refill=0.001,
                        budget=budget,
                    ),
                    dict(
                        name=team + "2",
                        keys=[other],
                        burst=burst,
                        refill=0.001,
                        budget=budget,
                    ),
                ]
            ),
        )
        await lifespan.__aenter__()
        app.state.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        return client

    start.sibling = sibling
    start.other = other
    lifespan = app.router.lifespan_context(app)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": "Bearer " + key},
    ) as client:
        yield start
        await app.state.client.aclose()
        await lifespan.__aexit__(None, None, None)


pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("mode", ["timeout", "503", "malformed"])
async def test_failover_and_open(setup, mode):
    hosts = []

    def handler(req):
        hosts.append(req.url.host)
        if "authorization" not in req.headers:
            if mode == "timeout":
                raise httpx.ReadTimeout("test")
            return httpx.Response(503 if mode == "503" else 200, text="?")
        return success(req)

    c = await setup(handler)
    for _ in range(4):
        r = await c.post(URL, json=BODY)
        assert r.headers["x-provider"] == "deepseek"
    assert len(hosts) == 7 and hosts.count("api.deepseek.com") == 4
    assert (await c.get("/v1/usage")).json()["spent"] == 204


@pytest.mark.parametrize("burst,budget,denied", [(7, 100000, 429), (100, 255, 402)])
async def test_concurrent(setup, burst, budget, denied):
    async def slow(req):
        await asyncio.sleep(0.05)
        return success(req)

    c = await setup(slow, burst, budget)
    responses = await asyncio.gather(*(c.post(URL, json=BODY) for _ in range(64)))
    count = min(burst, budget // 51)
    statuses = Counter(r.status_code for r in responses)
    print("64 simultaneous requests", statuses)
    assert statuses == {200: count, denied: 64 - count}
    row = (await c.get("/v1/usage")).json()
    assert row["spent"] == row["tokens"] == 51 * count and row["held"] == 0


@pytest.mark.parametrize("partial", [True, False])
async def test_sse(setup, partial):
    seen = []

    def handler(req):
        seen.append(req.url.host)
        if not partial and len(seen) == 1:
            return httpx.Response(502)
        return httpx.Response(200, text=FRAME + ("" if partial else END))

    c = await setup(handler)
    r = await c.post(URL, json={**BODY, "stream": True})
    assert r.text.startswith("data: ") and '"hi"' in r.text
    assert ("[DONE]" in r.text) == (not partial)
    assert ("interrupted" in r.text) == partial
    assert len(seen) == (1 if partial else 2)
    assert (await c.get("/v1/usage")).json()["spent"] == 51


async def test_outage_and_auth(setup):
    c = await setup(lambda req: httpx.Response(500))
    assert (
        await c.post(URL, json=BODY, headers={"Authorization": "invalid"})
    ).status_code == 401
    assert (await c.post(URL, json={})).status_code == 422
    assert (await c.post(URL, json=BODY)).status_code == 503
    row = (await c.get("/v1/usage")).json()
    assert row["spent"] == row["held"] == 0


async def test_storage_failure(setup, monkeypatch):
    c = await setup()

    async def down(*args):
        raise ConnectionError

    monkeypatch.setattr(app.state.redis, "eval", down)
    assert (await c.post(URL, json=BODY)).status_code == 503


async def test_key_rotation_and_team_isolation(setup):
    c = await setup(burst=1)
    assert (await c.post(URL, json=BODY)).status_code == 200
    for key, expected in [(setup.sibling, 429), (setup.other, 200)]:
        r = await c.post(URL, json=BODY, headers={"Authorization": "Bearer " + key})
        assert r.status_code == expected


@pytest.mark.parametrize(
    "usage,reported,charged",
    [
        (None, 0, 51),
        ({"prompt_tokens": 2, "completion_tokens": 1}, 3, 3),
        ({"prompt_tokens": 100, "completion_tokens": 1}, 101, 51),
    ],
)
async def test_reconciliation(setup, usage, reported, charged):
    c = await setup(lambda req: httpx.Response(200, json={**OK, "usage": usage}))
    assert (await c.post(URL, json=BODY)).status_code == 200
    row = (await c.get("/v1/usage")).json()
    assert row["spent"] == charged and row["held"] == 0
    assert row["reported_cost"] == reported


async def test_restart_preserves_budget_and_usage(monkeypatch):
    key = secrets.token_hex(32)
    team = secrets.token_hex(12)
    monkeypatch.setenv(
        "TEAMS_JSON",
        json.dumps([dict(name=team, keys=[key], budget=51, burst=10, refill=1)]),
    )
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("OLLAMA_INPUT", "1")
    monkeypatch.setenv("OLLAMA_OUTPUT", "1")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": "Bearer " + key},
    ) as client:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=httpx.MockTransport(success)) as mock,
        ):
            app.state.client = mock
            assert (await client.post(URL, json=BODY)).status_code == 200
            before = (await client.get("/v1/usage")).json()
            assert before["spent"] == before["tokens"] == 51
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=httpx.MockTransport(success)) as mock,
        ):
            app.state.client = mock
            assert (await client.get("/v1/usage")).json() == before
            assert (await client.post(URL, json=BODY)).status_code == 402
