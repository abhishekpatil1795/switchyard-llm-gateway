import asyncio

from fastapi import HTTPException

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
 team text PRIMARY KEY, spent bigint NOT NULL DEFAULT 0 CHECK(spent>=0),
 held bigint NOT NULL DEFAULT 0 CHECK(held>=0)
);
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS opening_tokens bigint NOT NULL DEFAULT 0 CHECK (opening_tokens>=0);
CREATE TABLE IF NOT EXISTS requests (
 id uuid PRIMARY KEY, team text REFERENCES accounts, created_at timestamptz DEFAULT now(),
 reserved bigint NOT NULL, status text DEFAULT 'pending', provider text,
 prompt bigint, completion bigint, cost bigint, charged bigint
);
CREATE INDEX IF NOT EXISTS requests_team ON requests(team);
"""

# Redis serializes the entire script. All workers use the same clock.
BUCKET = """
local t=redis.call('TIME')
local now=t[1]*1000000+t[2]
local capacity,rate=tonumber(ARGV[1]),tonumber(ARGV[2])
local state=redis.call('HMGET',KEYS[1],'tokens','ts')
local last=tonumber(state[2]) or now
now=math.max(now,last)
local tokens=math.min(capacity,(tonumber(state[1]) or capacity)+(now-last)*rate/1000000)
local wait=0
if tokens>=1 then tokens=tokens-1 else wait=math.ceil((1-tokens)/rate) end
redis.call('HSET',KEYS[1],'tokens',tokens,'ts',now)
redis.call('EXPIRE',KEYS[1],math.ceil(capacity/rate)+1)
return wait
"""


async def admit(db, redis, team, rid, amount):
    async with asyncio.timeout(5):
        wait = await redis.eval(
            BUCKET, 1, "gateway:" + team.name, team.burst, team.refill
        )
        if wait:
            raise HTTPException(429, "rate limit", headers={"Retry-After": str(wait)})
        async with db.acquire() as conn, conn.transaction():
            await conn.execute(
                "INSERT INTO accounts(team) VALUES($1) ON CONFLICT DO NOTHING",
                team.name,
            )
            ok = await conn.fetchval(
                """UPDATE accounts SET held=held+$2
            WHERE team=$1 AND spent+held+$2 <= $3 RETURNING true""",
                team.name,
                amount,
                team.budget,
            )
            if not ok:
                raise HTTPException(402, "budget exhausted")
            await conn.execute(
                "INSERT INTO requests(id,team,reserved) VALUES($1,$2,$3)",
                rid,
                team.name,
                amount,
            )


async def settle(db, rid, status, provider, usage):
    prompt, completion = usage or (None, None)
    cost = provider.cost(*usage) if usage else None
    # Conditional transition makes the ledger update safe to replay.
    async with asyncio.timeout(5):
        await db.execute(
            """
        WITH done AS (
          UPDATE requests SET status=$2,provider=$3,prompt=$4,completion=$5,cost=$6,
            charged=CASE WHEN $2='failed' THEN 0 ELSE least(reserved,coalesce($6,reserved)) END
          WHERE id=$1 AND status='pending' RETURNING team,reserved,charged
        )
        UPDATE accounts a SET spent=spent+d.charged,held=held-d.reserved
        FROM done d WHERE a.team=d.team""",
            rid,
            status,
            provider.name if provider else None,
            prompt,
            completion,
            cost,
        )
