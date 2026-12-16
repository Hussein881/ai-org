# HANDOFF (state carried between fresh sessions; keep ≤60 lines; overwrite, don't append)

## Active: Phase G (headless), S16 to S23 queued 2026-12-16. Next slice: S16.
- Founder approved the headless plan (`docs/state/plans/headless-plan.md`; D-054, D-055). Run slices in order;
  each reads only its own section + the plan section it names. Do not redeploy inside a slice (supervisor deploys the batch).
- The plan supersedes the F1/F6 founder decisions below (F1 -> S20, F6 -> S19/D-054).

## State 2026-12-16: S00 to S15 done and DEPLOYED.
- Live: everything on main (S00 to S15) since 2026-12-16 00:26 UTC; DB at migration 0010; worker runs main.
- Live E2E (supervisor) after the S15 deploy: chat (incl. backup/health answers), CEO plan -> Board -> approval ->
  step with real model output, engineering pipeline (real coder + QA), corrections, stop/resume, weekly review all WORK.
- Founder asked for a fresh start: run history wiped 2026-12-16 02:19 UTC after backup `20261216T021919Z`
  (restore test passed). Kept: users, roles, role_versions, constitution, app_settings, worker_control, provider_quota.
  Repo cleaned: only `main` (no slice branches, worktrees or stash); test logs/review files under artifacts/ removed.
- Project verdict PARTIAL (docs/FINAL_REPORT.md, updated 2026-12-16): early-slice review gaps, criteria 8/9/12 partial,
  phone check and outside-in scan not recorded.

## Open findings (FINAL_REPORT)
- F1 plan steps never start the coding pipeline (founder decision). F3 S04 H1/H2 timing items (accept or fix).
- F5 chat name check rejects a capitalised sentence start ("Your") -> fallback reply. Low; fix when convenient.
- F6 engineering-director route uses paid anthropic_api first (~1 cent per approved step).

## Founder next actions
1. `claude auth login` before 2026-12-18..21 (CLI sign-in expires).
2. Decide F1, F6, D-050; accept or schedule F3 and F5.
3. Phone check over Tailscale; outside-in port scan; off-machine backup destination.
4. Notification setup (postponed 2026-11-30): NOTION_FOUNDER_USER_ID + NTFY_* in /srv/aiorg/secrets/notify.env, restart worker.

## Facts the next session needs
- Nothing pushed: main is ahead of origin. Tags phase-a..d-done local only.
- The live worker runs from this working tree on **main**; a session on a slice branch must not restart it and must switch back to main.
- New code reaches the live stack only through RUNBOOK §4 (backup, rehearse, stop worker, `docker compose up -d --build`, start worker).
- Dashboard: http://100.66.205.39:8000 (Tailscale only). Laptop tunnel as the founder's own user, not aiorg (RUNBOOK header).
- Firewall (G8) applied: anything run as aiorg that dials 100.66.205.39 or 172.x is refused (use 127.0.0.1).
- Full pytest `bash scripts/test-db.sh -q -n 4` ~11 min; e2e `scripts/e2e-stack.sh up` then `test` ~9 min (rebuild after code changes).
- Shell: one command per call; `$?`, `&&` chains, loops and heredocs get blocked; use Edit/Write for files; lint via `uv run ruff|mypy`.
- Secrets status (names only): /srv/aiorg/artifacts/secrets-status.txt. Founder gates: docs/state/FOUNDER_GATES.md.

## Do not
- Don't run `sudo` (beyond D-036 lines) or read /srv/aiorg/secrets. Don't answer a founder gate yourself.
