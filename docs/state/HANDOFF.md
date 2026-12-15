# HANDOFF (state carried between fresh sessions; keep ≤60 lines; overwrite, don't append)

## S13 `[?]` MERGED to main 2026-12-15, waits for founder gate G8 (root step). Record slices/S13.md
- Built + reviewed (Claude r1 FAIL -> r2 PASS_WITH_NOTES) + full pytest 1070 passed + Playwright (see record):
  nightly backups 03:30 UTC to /srv/aiorg/backups (14 days) + weekly restore test, System health page (`/health`),
  briefing "System" section + weekly backup line, ops alerts, log rotation, secrets audit (clean), docs/RUNBOOK.md,
  deploy rehearsal/rollback (`app.ops.rehearse`; demonstrated on live data: 0005 -> 0010 -> back to 0005, 904/904 rows),
  S04 M8 fixed. Decision: keep 2 concurrent agents.
- **Founder (G8):** run `sudo bash scripts/bootstrap/s13-root-hardening.sh` (dry run) then `--apply --inbound
  [--lan-ports 445,...]`; write the result into FOUNDER_GATES G8. The host has global IPv6 and SSH/Samba/5580/9090 listen
  on `::` (maybe internet-reachable) until then. Next session on S13: check G8, verify listeners (`/health` page
  "public listeners"), set S13 `[x]` if only SSH + Tailscale remain, else record. Then S14.
- Backups/ops need the deploy below (the live worker runs main; ops starts with the next worker restart after deploy).
  The rehearsal proved the pending 0006-0010 migrations work on a copy of the live data. RUNBOOK §4 is the deploy recipe.

## S12 DONE 2026-12-15 (merged to main; record slices/S12.md). Next slice: S13 (Hardening, backups, private access; T2, opus)
- "Add department or project" form (Departments page) -> proposal waits in Approvals -> on approval: role cards on the org chart
  (status "Not active"), a department policy record (`enacted: false`), a ready-to-paste build slice, an empty briefing
  section in new briefings. The department stays inactive (`active=false`) until its own build slice; `core.tasks.create_task`
  refuses work for its roles. Skills page (read-only registry) + `skills.load_skill` gate (approved + pinned only).
  Claude reviewer r1 PASS_WITH_NOTES (7 lows, all fixed) -> r2 PASS. Full pytest 1017 passed; Playwright 39 passed + 1 skip.
  Decision D-052. Residuals in plans/post-implementation-checks.md.
- NOT live: needs migration 0010 = the same deploy as S08-S10 below (the Dockerfile now also copies skills/registry.yaml).
  Corrections and the weekly review still need `AIORG_CEO_LIVE_REPLY=true` on the worker.
- Founder: please knowingly confirm D-050 (coder sandbox can read the Claude sign-in and reach LAN/Tailscale). Claude CLI
  sign-in expires 2026-12-18..21: run `claude auth login` before then.

## Now
- Bootstrap: PARTIAL (2 items; see docs/state/bootstrap.md). Nothing pushed (no remote use yet)
- Done: S00-S05 `[x]` (S06 in Project backlog), tag phase-b-done. S05 live: daily briefing 06:30 UTC to Notion Inbox
- S05b, S07, S08, S09, S10, S12 `[x]`. Merged; S07-S12 not live (migrations 0006-0010 wait for the deploy). Tag `phase-d-done` set
  locally on main (nothing pushed). The Notion milestone page is NOT written (outward-facing; founder or a later session)
- **Process (D-047/D-049, read CLAUDE.md):** full suites once per slice before merge; verify rounds review only the repair
  diff; pre-existing defects go to post-implementation-checks / S13; max 3 review rounds.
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

## Build runner and gates
- Runner v2 + aiorg-notify installed by the founder (D-039); slices run headless via build-runner.service
- Gates removed (D-040): don't stop for founder decisions; take the smallest option within AUTONOMY limits and record it
- A test that runs a `claude_cli` step must stub `systemctl`: the gateway pauses it while build-runner is active
- A Gateway test helper's 5th positional arg is `is_build_active`; pass `halted=` by keyword

## Later
- docs/state/plans/post-implementation-checks.md: S04 items (H1 stop fence, H2 watcher restart, M8 first),
  S05 + S07 + S08 + S09 + S10 + S12 residuals. Re-check before S14
- Founder priorities (constitution): React dashboard creator, easy create/delete of specialists: no slice yet

## Facts the next session needs
- Root setup: scripts/bootstrap/root-setup.sh (founder runs with sudo). Claude: only the D-036 sudo lines
- Secret status (names, SET/EMPTY only): /srv/aiorg/artifacts/secrets-status.txt
- Founder decisions: docs/state/FOUNDER_GATES.md. Worker log: /srv/aiorg/artifacts/logs/aiorg-worker.log
- Tests: `bash scripts/test-db.sh <pytest args>`; never two pytest runs at once (shared DB). pre-commit ruff is
  stricter than `uv run ruff`. API types: `uv run python -m scripts.gen-openapi artifacts/openapi.json`, then
  `npm --prefix web run gen:api`
- e2e: `scripts/e2e-stack.sh up` / `test` / `down` (compose project aiorg-e2e, API 8001, PG 55434, fake worker). The stack
  serves a built image: run `up` again after any code change before `test`

## Do not
- Don't run `sudo` (beyond D-036 lines) or read /srv/aiorg/secrets. Don't answer a founder gate yourself.
