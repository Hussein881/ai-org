# HANDOFF (state carried between fresh sessions; keep ≤60 lines; overwrite, don't append)

## Now
- Bootstrap: PARTIAL (2 items; see docs/state/bootstrap.md). Nothing pushed (no remote use yet)
- Done: S00-S05 `[x]` (S06 in Project backlog), tag phase-b-done. S05 live: daily briefing 06:30 UTC to Notion Inbox
- S05b `[x]` (review partial), S07 `[x]` via D-043 (Codex FAIL, 4 lows accepted). Merged; S07 not live (migration 0006)
- **S08 `[!]` BLOCKED (2026-12-15)**: the D-046 round fixed the 3 r12 defects (5382e16, 456bfba; 672 pytest, e2e
  29/1 skip) but Codex r13 found 4 serious (slices/S08.md "Open defects (r13)"): Board prompt ignores the plan's
  class; secret task titles reach chat/briefing model context (S05/S07 paths); `redact_json` misses
  `{"password": "<value>"}`; escaped NUL in a rejected message's recipient/purpose breaks the rejection audit.
  Per D-046: no more patching. Branch unmerged, not live.
- **Proposal (smaller S08 scope, recommended; founder/supervisor decides per D-045):** split into
  S08a = chain of command + messages + approvals page + CEO/Board planning that keeps ONLY schema-validated fields
  (no raw reply copies at all, so no reply-redaction path) and accepts only founder_private requests (refused at
  creation otherwise); S08b (new, T2, before S09) = cross-cutting redaction/data-class hardening: key-aware
  `redact_json`, NUL-safe audit/event writes, class filter on chat/briefing context, title length after redaction.
  r13's 4 serious go to S08b's acceptance tests; S08a's review excludes S05/S07 paths it doesn't change
- Full pytest ~12 min (run_in_background, timeout 7200000), e2e ~6 min. Standing rule D-045
- **S08 deploy (founder, after merge), in this order. Never migrate while the old worker runs: it ignores the new
  dependency gates.** (1) `sudo -n systemctl stop aiorg-worker.service` (2) `docker compose up -d --build`
  (applies migrations 0006 + 0007, rebuilds the dashboard) (3) `sudo -n systemctl start aiorg-worker.service`.
  Once plans, messages or open requests exist, 0007 refuses to downgrade: back up the database before step 2
- The live worker (aiorg-worker.service) runs from this working tree, left on **main** (reviewed code). A session
  that checks out the S08 branch must not restart it, and switches back to main before it ends unless S08 merged.
  Main's code is already ahead of the live database (S07): do not restart the worker before deploying
- Dashboard: http://100.66.205.39:8000 (Tailscale IP only). Login = founder email in .env; password known only to the
  founder (reset: founder runs `uv run python -m app.cli set-password` over SSH, then `docker compose up -d`).
  Laptop: `ssh -N -L 18000:100.66.205.39:8000 aiorg@100.66.205.39`. Phone access failed 2026-11-30 (Tailscale app
  likely not connected). The running image predates S05b. No public Funnel (not asked for)

## Founder notification setup (postponed 2026-11-30; remind at the end of each slice until done)
- Add NOTION_FOUNDER_USER_ID + NTFY_URL/NTFY_TOPIC[/NTFY_TOKEN] to /srv/aiorg/secrets/notify.env,
  `sudo -n systemctl restart aiorg-worker.service` (after the deploy above), then Settings: enable "push action items
  to ntfy", "Send a test alert", set timezone (briefings use UTC until then). Notion @-mention did not notify (S05)

## Build runner and gates
- Runner v2 + aiorg-notify installed by the founder (D-039); slices run headless via build-runner.service
- Gates removed (D-040): don't stop for founder decisions; take the smallest option within AUTONOMY limits and record it
- A test that runs a `claude_cli` step must stub `systemctl`: the gateway pauses it while build-runner is active

## Later
- docs/state/plans/post-implementation-checks.md: S04 items (H1 stop fence, H2 watcher restart, M8 first),
  S05 + S07 residuals. Re-check before S14
- Founder priorities (constitution): React dashboard creator, easy create/delete of specialists: no slice yet

## Facts the next session needs
- Root setup: scripts/bootstrap/root-setup.sh (founder runs with sudo). Claude: only the D-036 sudo lines
- Secret status (names, SET/EMPTY only): /srv/aiorg/artifacts/secrets-status.txt
- Founder decisions: docs/state/FOUNDER_GATES.md. Worker log: /srv/aiorg/artifacts/logs/aiorg-worker.log
- Tests: `bash scripts/test-db.sh <pytest args>`; never two pytest runs at once (shared DB). pre-commit ruff is
  stricter than `uv run ruff`. API types: `uv run python -m scripts.gen-openapi artifacts/openapi.json`, then
  `npm --prefix web run gen:api`
- e2e: `scripts/e2e-stack.sh up` / `test` / `down` (compose project aiorg-e2e, API 8001, PG 55434, fake worker)
- Codex review: `codex exec --sandbox read-only "<prompt>" < /dev/null` (stdin must be closed)

## Do not
- Don't run `sudo` (beyond D-036 lines) or read /srv/aiorg/secrets. Don't answer a founder gate yourself.
