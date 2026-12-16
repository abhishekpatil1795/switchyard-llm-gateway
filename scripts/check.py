"""Run against disposable databases only."""

import os
import subprocess
import sys
from pathlib import Path


def environment():
    env = os.environ.copy()
    if "DATABASE_URL" not in env:
        password = next(
            x.split("=", 1)[1]
            for x in Path(".env").read_text().splitlines()
            if x.startswith("POSTGRES_PASSWORD=")
        )
        env["DATABASE_URL"] = (
            f"postgresql://postgres:{password}@127.0.0.1:15432/postgres"
        )
        if env.get("LEDGER_SCHEMA") == "switchyard":
            env["DATABASE_URL"] += "?role=switchyard_app&search_path=switchyard"
    env.setdefault("REDIS_URL", "redis://127.0.0.1:16379")
    return env


if __name__ == "__main__":
    sys.exit(
        subprocess.call(
            [sys.executable, "-m", "pytest", "-q", "-s", *sys.argv[1:]],
            env=environment(),
        )
    )
