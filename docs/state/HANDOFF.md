# HANDOFF (state carried between fresh sessions; keep ≤60 lines; overwrite, don't append)

## Active: Phase G (headless), S16 done 2026-12-16. Next slice: S17.
- Founder approved the headless plan (`docs/state/plans/headless-plan.md`; D-054, D-055). Run slices in order;
  each reads only its own section + the plan section it names. Do not redeploy inside a slice (supervisor deploys the batch).
- The plan supersedes the F1/F6 founder decisions below (F1 -> S20, F6 -> S19/D-054).
- S16 merged to main (not deployed): `app/ops/cli_auth.py`, Health "CLI sign-in" cards, alerts on state change. Record: slices/S16.md.
  The worker only watches after a restart (OpsState(cli_watch=True)). Gateway CLI failures that say sign-in is gone now carry
  `error_kind=auth_failed`. Lesson: only CLI-authored text (stderr, error events) may drive a status; transcripts/answers are untrusted.
- Flaky under `-n 4`: `tests/unit/test_sandbox.py::test_coder_network_cannot_reach_host_loopback` (SandboxUnavailable once; passes alone).

## State 2026-12-16: S00 to S15 done and DEPLOYED; S16 merged, not deployed.
- Live: everything on main up to S15 since 2026-12-16 00:26 UTC; DB at migration 0010; worker runs main (S16 needs a worker restart).
- Founder asked for a fresh start: run history wiped 2026-12-16 02:19 UTC after backup `20261216T021919Z`.
  Kept: users, roles, role_versions, constitution, app_settings, worker_control, provider_quota.
- Project verdict PARTIAL (docs/FINAL_REPORT.md): early-slice review gaps, criteria 8/9/12 partial, phone check and outside-in scan not recorded.

## Open findings (FINAL_REPORT)
- F1 plan steps never start the coding pipeline (-> S20). F3 S04 H1/H2 timing items (accept or fix).
- F5 chat name check rejects a capitalised sentence start ("Your") -> fallback reply. Low.
- F6 engineering-director route uses paid anthropic_api first (-> S19/D-054).

## Founder next actions
1. `claude auth login` before 2026-12-18..21 (CLI sign-in expires). After the S16 deploy run `claude auth status` once: if it prints
   no expiry date the card can't show days left (see post-implementation-checks S16).
2. Push `main` and tags to origin (plan H0). Accept or schedule F3 and F5.
3. Phone check over Tailscale; outside-in port scan; off-machine backup destination.
4. Notification setup (postponed 2026-11-30): NOTION_FOUNDER_USER_ID + NTFY_* in /srv/aiorg/secrets/notify.env, restart worker.

## Facts the next session needs
- Nothing pushed: main is ahead of origin. Tags phase-a..d-done local only.
- The live worker runs from this working tree on **main**; a session on a slice branch must not restart it and must switch back to main.
- New code reaches the live stack only through RUNBOOK §4 (backup, rehearse, stop worker, `docker compose up -d --build`, start worker).
- Dashboard: http://100.66.205.39:8000 (Tailscale only). Laptop tunnel as the founder's own user, not aiorg (RUNBOOK header).
- Firewall (G8) applied: anything run as aiorg that dials 100.66.205.39 or 172.x is refused (use 127.0.0.1).
- Full pytest `bash scripts/test-db.sh -q -n 4` ~10 min; e2e `scripts/e2e-stack.sh up` then `test` ~9.5 min (rebuild after code changes).
- Shell: one command per call; `$?`, `&&` chains, loops, heredocs and env-prefixed commands get blocked; use Edit/Write for files; lint via `uv run ruff|mypy`.
  Regenerate API types: `uv run python -c "import os,sys,runpy; os.environ['AIORG_SESSION_SECRET']='x'; sys.path.insert(0,'.'); sys.argv=['x','artifacts/openapi.json']; runpy.run_path('scripts/gen-openapi.py')"` then `npm --prefix web run gen:api`.
- Secrets status (names only): /srv/aiorg/artifacts/secrets-status.txt. Founder gates: docs/state/FOUNDER_GATES.md.

## Do not
- Don't run `sudo` (beyond D-036 lines) or read /srv/aiorg/secrets. Don't answer a founder gate yourself.
