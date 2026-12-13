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
  tests/integration/test_worker_crash.py passes outside build sessions (12/12); its failures inside sessions are environment-specific
- **S08 ESCALATION (MODEL_POLICY "Escalation rules (build)" rule 2, pre-approved; set by the setup session 2026-12-13): step 1: run Codex plan review r6 on Revision 5 only (does the two-gateway split close r5's data-exposure finding, and nothing new serious). If PASS/PASS_WITH_NOTES: implement per the plan. If FAIL: one revision by a `fable` subagent (Claude Fable 5.2; code-architect role), then Codex r7; PASS -> implement, FAIL -> BLOCKED with evidence. The plan review must pass before any code; no skipping it to the result review.**
- **S08 was BLOCKED at plan review (2026-12-13)**: branch slice/S08-ceo-chain-of-command, plan docs/state/plans/S08-plan.md
  (Revisions 1-5). Codex plan review r1-r5 all FAIL, narrowing to 1 serious (r5: shared gateway also feeds chat/briefings);
  fixed in Revision 5 but not re-reviewed, review rounds exhausted. No code yet. Next: one more plan review (r6) of Rev 5, or
  founder accepts result-review coverage. See slices/S08.md
- The live worker (aiorg-worker.service) runs from this working tree (main)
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
- Branch slice/S00-runner-fix, worktree .claude/worktrees/runner-fix. Tier T2. NO code changed yet
- Plan: docs/state/plans/S00-runner-fix-plan.md (on that branch). Codex plan review round 1 FAIL, items at
  the end of the plan. Next: revise plan (code-architect, opus) -> Codex re-review -> implement -> review
- Critical: runner can't parse annotated slice headers (S01-S05) nor the `S05b` id; slices run by hand
- After it: founder runs `sudo bash scripts/ops/install-units.sh`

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
- Tests: postgres:17-alpine `aiorg-testpg` on 127.0.0.1:55433 (user postgres, password via `docker inspect
  aiorg-testpg`, test-only), AIORG_TEST_DATABASE_URL. Never run two pytest runs at once (shared DB)
- e2e: compose project aiorg-e2e (127.0.0.1, API 8001, PG 55434) + fake-mode host worker; clear its
  model_usage/provider_quota first (5h call limit); run serially `--workers=1`.
  LD_LIBRARY_PATH=~/.local/pwlibs/root/usr/lib/x86_64-linux-gnu
- Codex review: `codex exec --sandbox read-only "<prompt>" < /dev/null` (stdin must be closed)

## Founder decisions pending
- Notification setup (above). All gates answered (D-040, 2026-12-13)

## Do not
- Don't run `sudo` (beyond D-036 lines) or read /srv/aiorg/secrets.
- Don't answer a founder gate on the founder's behalf.
