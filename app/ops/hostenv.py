"""The host database URL for operator CLIs, the same way scripts/host-env.sh builds it: from
AIORG_DATABASE_URL if set, else from the repo's .env (POSTGRES_PASSWORD, AIORG_PG_PORT). The value
is never printed."""

import os
from pathlib import Path


def _env_value(lines: list[str], name: str) -> str:
    value = ""
    for line in lines:
        if line.startswith(f"{name}="):
            value = line.split("=", 1)[1].strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        value = value[1:-1]
    return value


def database_url(env_file: Path = Path(".env")) -> str | None:
    if os.environ.get("AIORG_DATABASE_URL"):
        return os.environ["AIORG_DATABASE_URL"]
    try:
        lines = env_file.read_text().splitlines()
    except OSError:
        return None
    password = _env_value(lines, "POSTGRES_PASSWORD")
    if not password:
        return None
    port = _env_value(lines, "AIORG_PG_PORT") or "5432"
    return f"postgresql+psycopg://aiorg:{password}@127.0.0.1:{port}/aiorg"
