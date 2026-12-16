import json
import secrets
from pathlib import Path


def secret():
    return secrets.token_hex(32)


teams = [dict(name="demo", keys=[secret()], budget=1000000000, burst=10, refill=2)]
with Path(".env").open("x") as out:
    print(f"POSTGRES_PASSWORD={secret()}\nGRAFANA_PASSWORD={secret()}", file=out)
    print(f"TEAMS_JSON='{json.dumps(teams)}'", file=out)
print("Created .env with new credentials. Keep it private.")
