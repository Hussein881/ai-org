# HANDOFF (state carried between fresh sessions; keep ≤60 lines; overwrite, don't append)

## S13 DONE 2026-12-15 `[x]` (record slices/S13.md). Next slice: S14 (final end-to-end audit and report)
- Built + reviewed (Claude r1 FAIL -> r2 PASS_WITH_NOTES) + full pytest 1070 passed + Playwright (see record):
  nightly backups 03:30 UTC to /srv/aiorg/backups (14 days) + weekly restore test, System health page (`/health`),
  briefing "System" section + weekly backup line, ops alerts, log rotation, secrets audit (clean), docs/RUNBOOK.md,
  deploy rehearsal/rollback (`app.ops.rehearse`; demonstrated on live data: 0005 -> 0010 -> back to 0005, 904/904 rows),
  S04 M8 fixed. Decision: keep 2 concurrent agents.
- G8 applied by the founder (`--apply --inbound`, no `--lan-ports`): inbound only SSH + Tailscale (Samba, 5580, 8090, 9090
  now closed from the LAN too); egress guard for uid aiorg (no host/LAN/Tailscale addresses, no IPv6). aiorg-guard.service
  active + enabled. Undo: `sudo bash scripts/bootstrap/s13-root-hardening.sh --remove`.
- For S14: the `/health` "Open ports" card still lists firewalled wildcard ports (LOW, display only). Anything run as aiorg
  that dials 100.66.205.39 or a 172.x address now gets "connection refused" (use 127.0.0.1). An outside-in port scan from the
  LAN would confirm the firewall (the builder can't run one).
- Backups/ops need the deploy below (the live worker runs main; ops starts with the next worker restart after deploy).
  The rehearsal proved the pending 0006-0010 migrations work on a copy of the live data. RUNBOOK §4 is the deploy recipe.

## S12 DONE 2026-12-15 (record slices/S12.md): departments form + Skills page; not live until the deploy below
- Corrections and the weekly review still need `AIORG_CEO_LIVE_REPLY=true` on the worker. Founder: please knowingly confirm D-050 (coder sandbox reads the Claude sign-in; its LAN/Tailscale reach is now closed by
  G8). Claude CLI sign-in expires 2026-12-18..21: run `claude auth login` before then.

## Now
- Bootstrap PARTIAL (docs/state/bootstrap.md). Nothing pushed. `[x]`: S00-S05, S05b, S07-S10, S12, S13 (S06 in backlog).
  Live: up to S05 (daily briefing 06:30 UTC to Notion Inbox); S07-S13 wait for the deploy (migrations 0006-0010).
  Tags phase-b/phase-d-done local only. Notion milestone page NOT written (outward-facing)
- Full pytest: `bash scripts/test-db.sh -q -n 4` ~8 min, e2e ~8 min. Standing rule D-045. The test-runner subagent may be
  denied Bash: run the suites directly (redirect to artifacts/test-logs/, one command, no `&&`/`;` chains)
- **Deploy (founder), in this order. Never migrate while the old worker runs: it ignores the new dependency gates.**
  (1) `sudo -n systemctl stop aiorg-worker.service` (2) `docker compose up -d --build` (applies 0006-0010, rebuilds the
  dashboard) (3) `sudo -n systemctl start aiorg-worker.service`. Once plans, messages, policies or open requests exist,
  0007/0009 refuse to downgrade: back up the database before step 2
- The live worker (aiorg-worker.service) runs from this working tree, left on **main** (reviewed code). A session that
  checks out a slice branch must not restart it, and switches back to main before it ends. Main's code is ahead of the
  live database: do not restart the worker before deploying
- Dashboard: http://100.66.205.39:8000 (Tailscale IP only). Login = founder email in .env; password known only to the
  founder (reset: founder runs `uv run python -m app.cli set-password` over SSH, then `docker compose up -d`).
  Laptop: `ssh -N -L 18000:100.66.205.39:8000 aiorg@100.66.205.39`. No public Funnel (not asked for)

## Founder notification setup (postponed 2026-11-30; remind at the end of each slice until done)
- Add NOTION_FOUNDER_USER_ID + NTFY_URL/NTFY_TOPIC[/NTFY_TOKEN] to /srv/aiorg/secrets/notify.env,
  `sudo -n systemctl restart aiorg-worker.service` (after the deploy above), then Settings: enable "push action items
  to ntfy", "Send a test alert", set timezone (briefings and the weekly review use UTC until then)

## Build runner and tests
- Slices run headless via build-runner.service (D-039). A test that runs a `claude_cli` step must stub `systemctl`
  (the gateway pauses it while build-runner is active). Gateway test helper: pass `halted=` by keyword

## Later
- plans/post-implementation-checks.md: S04 H1/H2 + S05-S13 residuals (M8 fixed in S13). Re-check in S14
- Founder priorities (constitution): React dashboard creator, easy create/delete of specialists: no slice yet

## Facts the next session needs
- Root setup: scripts/bootstrap/root-setup.sh (founder runs with sudo). Claude: only the D-036 sudo lines
- Secret status (names, SET/EMPTY only): /srv/aiorg/artifacts/secrets-status.txt
- Founder decisions: docs/state/FOUNDER_GATES.md. Worker log: /srv/aiorg/artifacts/logs/aiorg-worker.log
- Tests: never two pytest runs at once (shared DB). pre-commit ruff is stricter than `uv run ruff`. API types:
  `uv run python -m scripts.gen-openapi artifacts/openapi.json`, then `npm --prefix web run gen:api`
- e2e: `scripts/e2e-stack.sh up` / `test` / `down` (compose project aiorg-e2e, API 8001, PG 55434, fake worker). The stack
  serves a built image: run `up` again after any code change before `test`

## Do not
- Don't run `sudo` (beyond D-036 lines) or read /srv/aiorg/secrets. Don't answer a founder gate yourself.
