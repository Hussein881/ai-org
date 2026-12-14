# HANDOFF (state carried between fresh sessions; keep ≤60 lines; overwrite, don't append)

## Now
- Bootstrap: PARTIAL (2 items; see docs/state/bootstrap.md)
- Done: S00-S05 `[x]` (S06 moved to Project backlog). Tag phase-b-done. Nothing pushed (no remote use yet)
- S05 live since 2026-11-28 21:52: daily briefing 06:30 UTC, Notion Inbox delivery working
- S05b Dashboard refresh `[x]` 2026-12-13 (review partial: Codex FAIL fixed in 1 repair round; see slices/S05b.md),
  merged to main.
- **S07 `[x]` 2026-12-13 via D-043**: Codex round 5 FAIL, its 4 defects classified low and recorded as accepted residual
  risks (slices/S07.md, post-implementation-checks.md). Review did not pass; recorded as such. Merged to main.
  Not live yet: migration 0006 must be applied, then restart worker + rebuild dashboard. Next: S08.
  test_worker_crash.py used to fail in build sessions (the build pause on claude_cli); fixed 2026-12-14 with a test stub (12/12)
- **S08 `[~]`: result review FAIL after 5 Codex rounds; all 4 repair rounds used** (slices/S08.md). Branch
  slice/S08-ceo-chain-of-command, code at b82911f (443 pytest, 47 vitest, 29 e2e pass). **Next session, exactly:**
  MODEL_POLICY escalation rule 2 = ONE attempt by a `fable` subagent (Agent tool, model fable) on the 3 open serious
  defects (slices/S08.md "Open after round 5") + their tests; then full pytest, e2e if web changed, one Codex round 6
  (prompt as in /review-slice, rate serious|low, no steering text; input artifacts/review/S08-input.md).
  PASS or only low -> record, post-implementation-checks, TASKS `[x]`, merge. Any serious -> `BLOCKED`, no more rounds.
  (The earlier `fable` use was the plan-review one, pre-approved for that gate only.) Full pytest takes ~13 min:
  run_in_background, timeout 7200000.
- **S08 deploy (founder, after merge), in this order. Never migrate while the old worker runs: it ignores the new
  dependency gates.** (1) `sudo -n systemctl stop aiorg-worker.service` (2) `docker compose up -d --build`
  (applies migrations 0006 + 0007, rebuilds the dashboard) (3) `sudo -n systemctl start aiorg-worker.service`.
  Once plans, messages or open requests exist, 0007 refuses to downgrade: back up the database before step 2.
- The live worker (aiorg-worker.service) runs from this working tree. **It is checked out on the S08 branch**, so a worker
  restart now would run unreviewed S08 code: don't restart it before S08 is merged
- Dashboard: http://100.66.205.39:8000 (bound to the Tailscale IP only). Login = founder email in .env;
  password known only to the founder. Reset: founder runs `uv run python -m app.cli set-password` in their
  own SSH terminal, then `docker compose up -d`. From a laptop: `ssh -N -L 18000:100.66.205.39:8000 aiorg@100.66.205.39`
  then http://localhost:18000. 2026-11-30: founder couldn't reach it from the phone; `tailscale ping` to
  the iPhone timed out (Tailscale app likely not connected). No public Funnel: founder hasn't asked for one

## e2e
- `scripts/e2e-stack.sh up`, then `scripts/e2e-stack.sh test` (serial Playwright, env set for you), then `down`
- The live dashboard (port 8000) runs the image built before S05b: founder runs `docker compose up -d --build`
  to see the new Today page

## Deferred to later slices: founder notification setup (founder decision 2026-11-30)
- Founder postponed this; remind the founder at the end of each slice until done:
  add NOTION_FOUNDER_USER_ID + NTFY_URL/NTFY_TOPIC[/NTFY_TOKEN] to /srv/aiorg/secrets/notify.env,
  `sudo -n systemctl restart aiorg-worker.service`, then Settings: enable "push action items to ntfy",
  "Send a test alert", set timezone (briefings use UTC until then)
- Known: Notion @-mention via API did NOT notify the phone (S05); ntfy is the fix once configured

## Build runner: v2 replaces the paused fix below (D-039, 2026-12-13)
- Runner v2 + aiorg-notify are installed by the founder from his checkout; slices run headless via build-runner.service
- Gates removed (D-040): don't stop for founder decisions; take the smallest option within AUTONOMY limits and record it

## (Superseded) build runner fix (founder asked for hands-free slices, 2026-11-27)
- Branch slice/S00-runner-fix, plan docs/state/plans/S00-runner-fix-plan.md (on that branch). No code changed; superseded above

## Post-implementation checks (deferred, founder decision)
- docs/state/plans/post-implementation-checks.md: S04 items (H1 stop fence, H2 watcher restart, M8 first)
  + S05 residuals. Re-check before S14
- Founder priorities in the constitution: React dashboard creator, then easy create/delete of specialists:
  no slice covers these yet (plan via Project backlog after the core org)

## Facts the next session needs
- Root setup: scripts/bootstrap/root-setup.sh (founder runs with sudo). Claude never uses sudo beyond D-036
  (exact form: `sudo -n systemctl restart aiorg-worker.service`, with ".service")
- Secret status (names, SET/EMPTY only): /srv/aiorg/artifacts/secrets-status.txt
- Founder decisions: docs/state/FOUNDER_GATES.md. Worker log: /srv/aiorg/artifacts/logs/aiorg-worker.log
- Tests: DB tests via `bash scripts/test-db.sh <pytest args>` (wraps test-only aiorg-testpg on 127.0.0.1:55433).
  Never run two pytest runs at once (shared DB). Commits: pre-commit's ruff is stricter than `uv run ruff`
- e2e: compose project aiorg-e2e (127.0.0.1, API 8001, PG 55434) + fake-mode host worker; clear its
  model_usage/provider_quota first (5h call limit); run serially `--workers=1`.
  LD_LIBRARY_PATH=~/.local/pwlibs/root/usr/lib/x86_64-linux-gnu
- Codex review: `codex exec --sandbox read-only "<prompt>" < /dev/null` (stdin must be closed)

## Founder decisions pending
- Notification setup (above). All gates answered (D-040, 2026-12-13)

## Do not
- Don't run `sudo` (beyond D-036 lines) or read /srv/aiorg/secrets.
- Don't answer a founder gate on the founder's behalf.
