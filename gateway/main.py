import asyncio
import json
import os
import time
import uuid
from contextlib import asynccontextmanager
from typing import Literal

import asyncpg
import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel, ConfigDict, Field
from redis.asyncio import Redis

from .config import digest, settings
from .store import SCHEMA, admit, settle

calls = Counter("gateway_requests", "Chat requests", ["status"])
attempts = Counter("gateway_attempts", "Routing decisions", ["provider", "result"])
tokens = Counter("gateway_tokens", "Reported tokens", ["provider", "kind"])
costs = Counter("gateway_cost_nanousd", "Reported cost", ["provider"])
latency = Histogram("gateway_seconds", "Chat time including generation")
errors = Counter("gateway_errors", "Infrastructure and accounting errors", ["kind"])


def log(event, **fields):
    print(json.dumps(dict(timestamp=time.time(), event=event, **fields)), flush=True)


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["user", "assistant", "system"]
    content: str = Field(min_length=1, max_length=16000, pattern=r"\S")


class Chat(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    model: Literal["auto"] = "auto"
    messages: list[Message] = Field(min_length=1, max_length=32)
    stream: bool = False
    max_tokens: int = Field(default=256, ge=1, le=4096)

    def reservation(self, providers):
        bound = 32 + sum(len(m.content.encode()) + 16 for m in self.messages)
        if bound > 65536:
            raise HTTPException(413, "prompt too large")
        return max(p.cost(bound, self.max_tokens) for p in providers)


class Breaker:
    # Single event loop. A generation prevents stale successes closing an open circuit.
    def __init__(self):
        self.failures = self.generation = self.until = 0
        self.probe = False

    def enter(self):
        if self.probe or time.monotonic() < self.until:
            return None
        self.probe = bool(self.until)
        return self.generation

    def finish(self, generation, success):
        if generation != self.generation:
            return
        self.probe = False
        if success:
            self.failures = self.until = 0
        elif success is False:
            self.failures += 1
            if self.failures >= 3:
                self.until = time.monotonic() + 30
                self.generation += 1


@asynccontextmanager
async def lifespan(app):
    s = app.state
    try:
        s.keys, s.providers = settings()
    except Exception:
        raise RuntimeError("Invalid team or provider settings") from None
    s.breakers = {p.name: Breaker() for p in s.providers}
    s.timeout = 90
    managed = os.getenv("LEDGER_SCHEMA") == "switchyard"
    async with (
        asyncpg.create_pool(
            os.environ["DATABASE_URL"],
            min_size=1,
            max_size=5 if managed else 12,
            timeout=12 if managed else 4,
            command_timeout=4,
        ) as s.db,
        Redis.from_url(
            os.environ["REDIS_URL"], socket_timeout=2, socket_connect_timeout=2
        ) as s.redis,
        httpx.AsyncClient(
            timeout=httpx.Timeout(45, connect=4), trust_env=False
        ) as s.client,
    ):
        async with s.db.acquire() as conn, conn.transaction():
            if managed:
                if await conn.fetchval("SELECT current_schema()") != "switchyard":
                    raise RuntimeError("Unexpected ledger schema")
                await conn.execute(
                    "SELECT opening_tokens FROM accounts, requests LIMIT 0"
                )
            else:
                await conn.execute("SELECT pg_advisory_xact_lock(138727)")
                await conn.execute(SCHEMA)
        await s.redis.ping()
        yield


app = FastAPI(lifespan=lifespan)


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return JSONResponse({"detail": "invalid request"}, 422)


def authenticate(request):
    scheme, _, key = request.headers.get("authorization", "").partition(" ")
    team = request.app.state.keys.get(digest(key))
    if scheme.lower() != "bearer" or not team:
        raise HTTPException(401, "invalid key", headers={"WWW-Authenticate": "Bearer"})
    return team


@app.get("/metrics")
async def metrics(request: Request):
    if os.getenv("LOCAL_ENGINE"):
        authenticate(request)
    return Response(generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})


@app.get("/ready")
async def ready(request: Request):
    s = request.app.state
    try:
        async with asyncio.timeout(5):
            await s.redis.ping()
            await s.db.fetchval("SELECT 1")
    except Exception:
        raise HTTPException(503, "storage unavailable") from None
    return {"ready": True}


@app.get("/v1/usage")
async def usage(request: Request):
    team = authenticate(request)
    try:
        async with asyncio.timeout(5):
            row = await request.app.state.db.fetchrow(
                """SELECT spent,held,
            opening_tokens + (SELECT coalesce(sum(prompt+completion),0) FROM requests WHERE team=$1) AS tokens,
            (SELECT coalesce(sum(cost),0) FROM requests WHERE team=$1) AS reported_cost
            FROM accounts WHERE team=$1""",
                team.name,
            )
    except Exception:
        raise HTTPException(503, "storage unavailable") from None
    return dict(
        team=team.name,
        budget=team.budget,
        **(dict(row) if row else dict(spent=0, held=0, tokens=0, reported_cost=0)),
    )


def parse_usage(data):
    if not data.get("usage"):
        return None
    values = tuple(data["usage"][k] for k in ("prompt_tokens", "completion_tokens"))
    if any(type(v) is not int or not 0 <= v <= 10**8 for v in values):
        raise ValueError
    return values


async def frames(response):
    async for line in response.aiter_lines():
        if not line or line.startswith(":"):
            continue
        if not line.startswith("data:"):
            raise ValueError
        raw = line[5:].strip()
        if raw == "[DONE]":
            return
        data = json.loads(raw)
        if "error" in data or not isinstance(data.get("choices"), list):
            raise ValueError
        if data["choices"]:
            if not isinstance(data["choices"][0]["delta"], dict):
                raise ValueError
        elif not data.get("usage"):
            raise ValueError
        yield data, parse_usage(data)
    raise ValueError("truncated stream")


UPSTREAM_ERRORS = (
    httpx.HTTPError,
    TimeoutError,
    ValueError,
    KeyError,
    TypeError,
    IndexError,
    AttributeError,
    StopAsyncIteration,
)


class RoutedResponse(Response):
    def __init__(self, state, chat, rid, amount):
        super().__init__()
        self.state, self.chat, self.rid, self.amount = state, chat, rid, amount
        self.settled = False
        self.status = "failed"
        self.provider = self.usage = None

    async def stream_body(self, first, events):
        try:
            data, self.usage = first
            yield "data: " + json.dumps(data) + "\n\n"
            async for data, counts in events:
                self.usage = counts or self.usage
                yield "data: " + json.dumps(data) + "\n\n"
            self.status = "ok"
            yield "data: [DONE]\n\n"
        except UPSTREAM_ERRORS:
            yield 'data: {"error":"upstream interrupted"}\n\n'

    async def route(self, scope, receive, send):
        s = self.state
        headers = {"X-Request-ID": str(self.rid)}
        for p in s.providers:
            breaker = s.breakers[p.name]
            ticket = breaker.enter()
            if ticket is None:
                attempts.labels(p.name, "open").inc()
                continue
            payload = self.chat.model_dump()
            payload["model"] = p.model
            auth = {}
            if p.key:
                auth["Authorization"] = "Bearer " + p.key.get_secret_value()
            if self.chat.stream:
                payload["stream_options"] = {"include_usage": True}
            result = None
            try:
                async with (
                    asyncio.timeout(s.timeout),
                    s.client.stream(
                        "POST",
                        str(p.url).rstrip("/") + "/chat/completions",
                        json=payload,
                        headers=auth,
                    ) as resp,
                ):
                    resp.raise_for_status()
                    headers["X-Provider"] = p.name
                    if self.chat.stream:
                        events = frames(resp)
                        first = await anext(events)
                        self.status = "partial"
                        self.provider = p
                        out = StreamingResponse(
                            self.stream_body(first, events),
                            media_type="text/event-stream",
                            headers={
                                **headers,
                                "X-Accel-Buffering": "no",
                                "Cache-Control": "no-cache",
                            },
                        )
                    else:
                        await resp.aread()
                        data = resp.json()
                        if not isinstance(
                            data["choices"][0]["message"]["content"], str
                        ):
                            raise ValueError
                        self.usage = parse_usage(data)
                        out = JSONResponse(data, headers=headers)
                        self.provider = p
                        self.status = "ok"
                        await self.finalize()
                    await out(scope, receive, send)
                    result = self.status == "ok"
                    return
            except UPSTREAM_ERRORS:
                result = False
                if self.provider:
                    return
            finally:
                breaker.finish(ticket, result)
                attempts.labels(
                    p.name,
                    {True: "success", False: "failure", None: "cancelled"}[result],
                ).inc()
        await JSONResponse(
            {"detail": "providers unavailable"},
            503,
            headers={"X-Request-ID": str(self.rid)},
        )(scope, receive, send)

    async def __call__(self, scope, receive, send):
        start = time.monotonic()
        try:
            await self.route(scope, receive, send)
        finally:
            name = self.provider.name if self.provider else "none"
            if self.usage:
                for kind, n in zip(("input", "output"), self.usage):
                    tokens.labels(name, kind).inc(n)
                cost = self.provider.cost(*self.usage)
                costs.labels(name).inc(cost)
                if cost > self.amount:
                    errors.labels("overrun").inc()
            elif self.provider:
                errors.labels("missing_usage").inc()
            calls.labels(self.status).inc()
            latency.observe(time.monotonic() - start)
            log("completion", id=str(self.rid), provider=name, status=self.status)
            if not self.settled:
                await self.finalize()

    async def finalize(self):
        self.settled = True
        try:
            await asyncio.shield(
                settle(self.state.db, self.rid, self.status, self.provider, self.usage)
            )
        except Exception:
            errors.labels("settlement").inc()
            log("settlement_failed", id=str(self.rid))


@app.post("/v1/chat/completions", response_model=None)
async def chat(request: Request, body: Chat):
    team = authenticate(request)
    s = request.app.state
    rid = uuid.uuid4()
    amount = body.reservation(s.providers)
    try:
        await admit(s.db, s.redis, team, rid, amount)
    except HTTPException as exc:
        calls.labels(str(exc.status_code)).inc()
        raise
    except Exception:
        errors.labels("admission").inc()
        raise HTTPException(503, "storage unavailable") from None
    return RoutedResponse(s, body, rid, amount)
