#!/usr/bin/env bash
# Runs pytest against the throwaway test Postgres (container aiorg-testpg, 127.0.0.1:55433).
# Builds AIORG_TEST_DATABASE_URL from the container's test-only password without printing it,
# so sessions don't need an env-prefixed command. Allowed in .claude/settings.json (founder-approved 2026-12-14).
# Usage: bash scripts/test-db.sh [pytest args...]   e.g. bash scripts/test-db.sh -q tests/integration
set -euo pipefail
cd "$(dirname "$0")/.."
container=aiorg-testpg
if [[ $(docker inspect -f '{{.State.Running}}' "$container" 2>/dev/null) != true ]]; then
  docker start "$container" >/dev/null
  for _ in $(seq 30); do docker exec "$container" pg_isready -q -U postgres && break; sleep 1; done
fi
pw=$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$container" | sed -n 's/^POSTGRES_PASSWORD=//p')
[[ -n $pw ]] || { echo "test-db.sh: no POSTGRES_PASSWORD on $container" >&2; exit 2; }
export AIORG_TEST_DATABASE_URL="postgresql+psycopg://postgres:${pw}@127.0.0.1:55433/postgres"
unset pw
exec uv run pytest "$@"
