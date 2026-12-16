# HANDOFF (state carried between fresh sessions; keep ≤60 lines; overwrite, don't append)

## Active: Phase G (headless), S17 IN PROGRESS (checkpoint 2, branch `slice/S17-settings-autonomy`).
- Founder approved the headless plan (`docs/state/plans/headless-plan.md`; D-054, D-055). Run slices in order;
  each reads only its own section + the plan section it names. Do not redeploy inside a slice (supervisor deploys the batch).
- This file is an uncommitted copy on main: run `git checkout -- docs/state/HANDOFF.md` then
  `git checkout slice/S17-settings-autonomy` (the branch holds the same text, committed).
- S17: all code + tests are written and committed (plan steps 1-7). Read `docs/state/slices/S17.md` first.
  Next session, in order:
  1. `/review-slice` round 1 (T2, Claude reviewer, whole diff `main...slice/S17-settings-autonomy`).
     Acceptance: TASKS.md S17. Test summary: in S17.md "Test runs (session 2)".
  2. Repairs (max 2 verify rounds, D-047), targeted tests only.
  3. Full pytest once (`bash scripts/test-db.sh -q -n 4`), full Playwright once
     (`bash scripts/e2e-stack.sh test`; web/ changed). Then merge to main, record, `[x]`.
- Docker builds fail DNS inside compose (host DNS works). For e2e after a web/ or app/ change:
  `docker build --network host -t aiorg-e2e-api .` then `bash scripts/e2e-stack.sh up --no-build`.
  The e2e stack is currently UP (built from commit 6026599).
- S16 merged to main (not deployed). Worker only watches CLI sign-in after a restart.
- Flaky under `-n 4`: `tests/unit/test_sandbox.py::test_coder_network_cannot_reach_host_loopback`.

## State 2026-12-16: S00 to S15 done and DEPLOYED; S16 merged, not deployed.
- Live: everything on main up to S15; DB at migration 0010 (S17 adds 0011); worker runs main.
- Run history wiped 2026-12-16 02:19 UTC after backup `20261216T021919Z`.
- Project verdict PARTIAL (docs/FINAL_REPORT.md).

## Open findings (FINAL_REPORT)
- F1 plan steps never start the coding pipeline (-> S20). F3 S04 H1/H2 timing items (accept or fix).
- F5 chat name check rejects a capitalised sentence start ("Your") -> fallback reply. Low.
- F6 engineering-director route uses paid anthropic_api first (-> S19/D-054; S17 route override can reorder it).

## Founder next actions
1. `claude auth login` before 2026-12-18..21 (CLI sign-in expires). After the S16 deploy run `claude auth status` once.
2. Push `main` and tags to origin (plan H0). Accept or schedule F3 and F5.
3. Phone check over Tailscale; outside-in port scan; off-machine backup destination.
4. Notification setup: NOTION_FOUNDER_USER_ID + NTFY_* in /srv/aiorg/secrets/notify.env, restart worker.
5. After the S17 deploy the org runs plans headless by default (D-054); Settings > Autonomy switches it.

## Facts the next session needs
- Nothing pushed: main is ahead of origin. Tags phase-a..d-done local only.
- The live worker runs from this working tree on **main**; a session on a slice branch must not restart it and must switch back to main.
- New code reaches the live stack only through RUNBOOK §4.
- Dashboard: http://100.66.205.39:8000 (Tailscale only). Firewall (G8): as aiorg use 127.0.0.1.
- Full pytest `bash scripts/test-db.sh -q -n 4` ~10 min; e2e `scripts/e2e-stack.sh up` then `test` ~9.5 min.
- Shell: one command per call; `$?`, loops, heredocs and env-prefixed commands get blocked; use Edit/Write for files; lint via `uv run ruff|mypy`.
  Regenerate API types: `uv run python -c "import os,sys,runpy; os.environ['AIORG_SESSION_SECRET']='x'; sys.path.insert(0,'.'); sys.argv=['x','artifacts/openapi.json']; runpy.run_path('scripts/gen-openapi.py')"` then `npm --prefix web run gen:api`.
- Pydantic Field: use `Field(default=..., ge=...)` (positional default trips mypy).
- Secrets status (names only): /srv/aiorg/artifacts/secrets-status.txt. Founder gates: docs/state/FOUNDER_GATES.md.

## Do not
- Don't run `sudo` (beyond D-036 lines) or read /srv/aiorg/secrets. Don't answer a founder gate yourself.
