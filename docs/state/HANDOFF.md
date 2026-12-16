# HANDOFF (state carried between fresh sessions; keep ≤60 lines; overwrite, don't append)

## Next: S21 IN PROGRESS (`[~]`) on branch `slice/S21-real-repos` (checkout it; never restart the worker from it).
- Session 1: plan + chunk A (registry, workspace, egress proxy); session 2: chunk B (pipeline on the task's repo,
  install, CLAUDE.md, PR/local-merge); session 3: chunk C backend (`app/ops/deploy.py` auto-deploy + rollback,
  `auto_deploy` setting, deploy on `/api/system/health`; commit 9d2b172). `docs/state/slices/S21.md` "Remaining"
  lists C-web, D, E in order: do them from there; don't re-plan. Read that record first, then only the files it
  names (D: `app/ctl.py`, `app/api/settings.py`, web Settings/Tasks/Health pages, `web/e2e/s18.spec.ts` pattern).

## S20 DONE 2026-12-16, merged to main, not deployed (record slices/S20.md).
- S20: cheap checks before QA, QA on claude_cli read-only (no test tool), verify rounds, fingerprints (repeat → failed_qa +
  alert), no-progress stop, out-of-scope → draft backlog task, warm coder sessions, F1 (plan steps code). Migration 0014.
- Review: R1 FAIL (scope fail-open) → repaired by class → R2 PASS_WITH_NOTES. Full pytest 1449; Playwright 73 + 1 skip.
- F1 side effect: the CEO can only assign the Director, so every approved plan step now runs the coding pipeline.
- e2e: the e2e DB persists across `up`; if `s08` times out in its last axe scan, run `e2e-stack.sh down` then `up --no-build`.

## S19 DONE 2026-12-16 (merged to main, not deployed; record slices/S19.md).
- CEO drafts, Codex CoS critiques, CEO finalises (`deliberations`, 0013); Deliberation tab + `/usage` card. Full pytest 1429.
- Deploying S16-S20 needs migrations 0011-0014 (0014 = S20), an API image rebuild and a worker restart. After deploy check once: a real plan
  shows a Codex critique; one coder task shows `run.step` lines on Activity (else record a real stream, fix `StepTracker`).

## Phase G (headless): plan `docs/state/plans/headless-plan.md` (D-054, D-055); S17, S18 done (records in slices/).
- Run slices in order; each reads only its own section + the plan section it names. No redeploy inside a slice.
- Docker builds fail DNS inside compose (host DNS works). For e2e after a web/ or app/ change:
  `docker build --network host -t aiorg-e2e-api .` then `bash scripts/e2e-stack.sh up --no-build`.
- E2E specs must not leave `running` tasks with a run older than 60 s (the worker restarts itself on orphans). Seed rows that start
  now and delete them in `afterEach` (see web/e2e/s18.spec.ts).
- Flaky under load: `tests/unit/test_sandbox.py::test_coder_network_cannot_reach_host_loopback` (`-n 4`); e2e timing waits in
  `s05b` (30 s limit) and `s08` (edge pulse), both pass alone.

## State 2026-12-16: S00 to S15 done and DEPLOYED; S16 to S20 merged, not deployed.
- Live: everything on main up to S15; DB at migration 0010 (S17 adds 0011, S18 0012, S19 0013); worker runs main.
- Run history wiped 2026-12-16 02:19 UTC after backup `20261216T021919Z`.
- Project verdict PARTIAL (docs/FINAL_REPORT.md).

## Open findings (FINAL_REPORT)
- F1 fixed in S20 (merged, not deployed). F3 S04 H1/H2 timing items (accept or fix).
- F5 chat name check rejects a capitalised sentence start ("Your") -> fallback reply. Low.
- F6 engineering-director route uses paid anthropic_api first (-> S19/D-054; S17 route override can reorder it).
- Pre-existing, in post-implementation-checks: AlertBell label says "100 unread" but shows "99+" (axe fails above 99 unread).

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
- Full pytest `bash scripts/test-db.sh -q -n 4` ~10 min; e2e `scripts/e2e-stack.sh up` then `test` ~12 min.
- Shell: one command per call; `$?`, loops, heredocs, sed -i, pkill and env-prefixed commands get blocked; use Edit/Write for files; lint via `uv run ruff|mypy`.
  Background runs can be stopped with TaskStop. Regenerate API types: `uv run python -c "import os,sys,runpy; os.environ['AIORG_SESSION_SECRET']='x'; sys.path.insert(0,'.'); sys.argv=['x','artifacts/openapi.json']; runpy.run_path('scripts/gen-openapi.py')"` then `npm --prefix web run gen:api`.
- Pydantic Field: use `Field(default=..., ge=...)` (positional default trips mypy).
- Secrets status (names only): /srv/aiorg/artifacts/secrets-status.txt. Founder gates: docs/state/FOUNDER_GATES.md.

## Do not
- Don't run `sudo` (beyond D-036 lines) or read /srv/aiorg/secrets. Don't answer a founder gate yourself.
