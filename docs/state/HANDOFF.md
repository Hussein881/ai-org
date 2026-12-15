# HANDOFF (state carried between fresh sessions; keep ≤60 lines; overwrite, don't append)

## S10 DONE 2026-12-15 (merged to main; record slices/S10.md). Next slice: S12 (S11 is merged into S10)
- Versioned founder policies (general, briefing, classification; fixed schema) with diff + one-click revert; "Correct this"
  (approvals, briefing items, chat) -> Chief of Staff drafts -> new version approved by the correction + alert with the diff.
  Constitution lines from a correction wait in Approvals. Weekly review (Sunday 18:00, Settings) with <=3 proposals in
  Approvals. Claude reviewer r1 PASS_WITH_NOTES (static) -> r2 PASS. Full pytest 974 passed; Playwright 35 passed + 1 skip.
  Lows in plans/post-implementation-checks.md. Decision D-051.
- NOT live: needs migration 0009 = the same deploy as S08/S09 below (stop worker, `docker compose up -d --build`, start
  worker). Corrections and the weekly review need `AIORG_CEO_LIVE_REPLY=true` on the worker (founder-private text goes to
  a model); without it a correction ends `failed` with a Retry button and a review has numbers only.
- Founder: please knowingly confirm D-050 (coder sandbox can read the Claude sign-in and reach LAN/Tailscale). Claude CLI
  sign-in expires 2026-12-18..21: run `claude auth login` before then.

## Now
- Bootstrap: PARTIAL (2 items; see docs/state/bootstrap.md). Nothing pushed (no remote use yet)
- Done: S00-S05 `[x]` (S06 in Project backlog), tag phase-b-done. S05 live: daily briefing 06:30 UTC to Notion Inbox
- S05b `[x]`, S07 `[x]`, S08 `[x]`, S09 `[x]`, S10 `[x]`. Merged; S07-S10 not live (migrations 0006-0009 wait for the deploy)
- **Process (D-047/D-049, read CLAUDE.md):** full suites once per slice before merge; verify rounds review only the repair
  diff; pre-existing defects go to post-implementation-checks / S13; max 3 review rounds.
- Full pytest: `bash scripts/test-db.sh -q -n 4` ~8 min, e2e ~7 min. Standing rule D-045. The test-runner subagent may be
  denied Bash: run the suites directly (redirect to artifacts/test-logs/, one command, no `&&`/`;` chains)
- **Deploy (founder), in this order. Never migrate while the old worker runs: it ignores the new dependency gates.**
  (1) `sudo -n systemctl stop aiorg-worker.service` (2) `docker compose up -d --build` (applies 0006-0009, rebuilds the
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

## Build runner and gates
- Runner v2 + aiorg-notify installed by the founder (D-039); slices run headless via build-runner.service
- Gates removed (D-040): don't stop for founder decisions; take the smallest option within AUTONOMY limits and record it
- A test that runs a `claude_cli` step must stub `systemctl`: the gateway pauses it while build-runner is active
- A Gateway test helper's 5th positional arg is `is_build_active`; pass `halted=` by keyword

## Later
- docs/state/plans/post-implementation-checks.md: S04 items (H1 stop fence, H2 watcher restart, M8 first),
  S05 + S07 + S08 + S09 + S10 residuals. Re-check before S14
- Founder priorities (constitution): React dashboard creator, easy create/delete of specialists: no slice yet

## Facts the next session needs
- Root setup: scripts/bootstrap/root-setup.sh (founder runs with sudo). Claude: only the D-036 sudo lines
- Secret status (names, SET/EMPTY only): /srv/aiorg/artifacts/secrets-status.txt
- Founder decisions: docs/state/FOUNDER_GATES.md. Worker log: /srv/aiorg/artifacts/logs/aiorg-worker.log
- Tests: `bash scripts/test-db.sh <pytest args>`; never two pytest runs at once (shared DB). pre-commit ruff is
  stricter than `uv run ruff`. API types: `uv run python -m scripts.gen-openapi artifacts/openapi.json`, then
  `npm --prefix web run gen:api`
- e2e: `scripts/e2e-stack.sh up` / `test` / `down` (compose project aiorg-e2e, API 8001, PG 55434, fake worker)

## Do not
- Don't run `sudo` (beyond D-036 lines) or read /srv/aiorg/secrets. Don't answer a founder gate yourself.
