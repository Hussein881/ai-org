#!/usr/bin/env bash
# Throwaway e2e stack for Playwright: compose project aiorg-e2e on 127.0.0.1:8001 (PG 55434)
# plus a fake-mode host worker. Test-only credentials are generated into var/e2e/ (gitignored).
#   scripts/e2e-stack.sh up     # build + start, prints the env to export for `npx playwright test`
#   scripts/e2e-stack.sh down   # stop worker, remove containers and volume
set -euo pipefail
cd "$(dirname "$0")/.."
D=var/e2e; mkdir -p "$D"
case "${1:-up}" in
  up)
    if [[ ! -f $D/e2e.env ]]; then
      pw=$(openssl rand -hex 12); echo "$pw" > "$D/password"
      hash=$(uv run python -c "import sys;from argon2 import PasswordHasher;print(PasswordHasher().hash(sys.argv[1]))" "$pw")
      cat > "$D/e2e.env" <<ENV
POSTGRES_PASSWORD=$(openssl rand -hex 12)
AIORG_SESSION_SECRET=$(openssl rand -hex 32)
AIORG_FOUNDER_EMAIL=e2e@example.test
AIORG_FOUNDER_PASSWORD_HASH='$hash'
AIORG_BIND_IP=127.0.0.1
AIORG_API_PORT=8001
AIORG_PG_PORT=55434
ENV
    fi
    # `up --no-build`: use an aiorg-e2e-api image built beforehand (e.g. `docker build --network
    # host -t aiorg-e2e-api .` when DNS inside compose builds fails)
    build=--build; [[ ${2:-} == --no-build ]] && build=--no-build
    docker compose -p aiorg-e2e --env-file "$D/e2e.env" up -d "$build" --wait >/dev/null
    [[ -f $D/worker.pid ]] && kill "$(cat "$D/worker.pid")" 2>/dev/null || true
    pgpw=$(sed -n 's/^POSTGRES_PASSWORD=//p' "$D/e2e.env")
    # A worker pauses claude_cli (even the fake one) while build-runner is active, so the suite
    # would depend on what this machine is doing. The pause itself is covered by gateway tests.
    mkdir -p "$D/bin"
    printf '#!/bin/sh\necho inactive\n' > "$D/bin/systemctl"
    chmod 0755 "$D/bin/systemctl"
    (PATH="$PWD/$D/bin:$PATH" AIORG_DATABASE_URL="postgresql+psycopg://aiorg:${pgpw}@127.0.0.1:55434/aiorg" AIORG_GATEWAY_MODE=fake \
      AIORG_FAKE_PLANNING=true AIORG_FAKE_CODING=true AIORG_WORKSPACES_DIR="$PWD/$D/workspaces" \
      PYTHONUNBUFFERED=1 exec .venv/bin/python -m app.workers.host) > "$D/worker.log" 2>&1 &
    echo $! > "$D/worker.pid"
    # the fake provider has a 5h call limit: start each run with an empty ledger
    docker exec aiorg-e2e-postgres-1 psql -U aiorg -d aiorg -qc "delete from model_usage; delete from provider_quota;"
    # the e2e database outlives runs: 100+ unread alerts would trip an a11y rule on the bell (post-implementation-checks)
    docker exec aiorg-e2e-postgres-1 psql -U aiorg -d aiorg -qc "update alerts set read_at = now() where read_at is null;"
    # S17: the specs written before S17 walk the Board + founder path (autonomy approve_all); the
    # S17 spec switches levels itself and puts this back
    docker exec aiorg-e2e-postgres-1 psql -U aiorg -d aiorg -qc "insert into app_settings (key, value, actor, updated_at) values ('autonomy', '{\"level\": \"approve_all\"}', 'e2e', now()) on conflict (key) do update set value = excluded.value, updated_at = now();"
    echo "export E2E_BASE_URL=http://127.0.0.1:8001 E2E_EMAIL=e2e@example.test E2E_PASSWORD=\$(cat $PWD/$D/password) LD_LIBRARY_PATH=$HOME/.local/pwlibs/root/usr/lib/x86_64-linux-gnu"
    ;;
  test)  # scripts/e2e-stack.sh test [playwright args]: run the suite serially against the running stack
    shift
    cd web
    E2E_BASE_URL=http://127.0.0.1:8001 E2E_EMAIL=e2e@example.test E2E_PASSWORD=$(cat "../$D/password") \
      LD_LIBRARY_PATH=$HOME/.local/pwlibs/root/usr/lib/x86_64-linux-gnu exec npx playwright test --workers=1 "$@"
    ;;
  down)
    [[ -f $D/worker.pid ]] && kill "$(cat "$D/worker.pid")" 2>/dev/null || true
    rm -f "$D/worker.pid"
    docker compose -p aiorg-e2e --env-file "$D/e2e.env" down -v >/dev/null
    ;;
esac
