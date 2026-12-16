# HANDOFF (state carried between fresh sessions; keep ≤60 lines; overwrite, don't append)

## Next: S23 (Headless operations), `[ ]`, depends S22 (done).
## S22 DONE 2026-12-16, merged to main, not deployed (record slices/S22.md).
- Prompt caching (anthropic_api), repo context pack, QA lessons, Usage > Context card; migration 0016.
- Review R1 PASS_WITH_NOTES; full pytest 1546 + 2 skip; Playwright 77 + 1 skip. The 40% repair-prompt target is missed (16% / 1%).
- The importer tests use `tests/fixtures/tasks_snapshot.md`, so slice status markers no longer affect them.

## S21 DONE 2026-12-16, merged to main, not deployed (record slices/S21.md).
- Repo registry (migration 0015, Settings > Repositories, Tasks > New picker), bare cache per repo + isolated task clone,
  install step via host CONNECT proxy (PyPI/npm only), repo CLAUDE.md to the coder, PR (outside, never merged) or
  local-merge (ai-org only) + D-055 self-deploy with rollback, `aiorgctl import-slices` (drafts by default).
- An ai-org merge the live tree can't take (main checked out) lands on branch `org/main` in the live tree; the deploy
  ff-merges it. With auto-deploy off, merge `org/main` by hand before committing to main, or new ai-org tasks hit "diverged".
- Follow-up root step (after one imported slice ran end to end): `sudo systemctl disable --now build-runner.service`.
- Live smoke: `bash scripts/test-db.sh -m live tests/integration/test_s21_live.py -q -s` (uses CLI quota).

## S20 DONE 2026-12-16 (merged, not deployed; slices/S20.md). QA loop guards, warm coder sessions; migration 0014.
- F1 side effect: the CEO can only assign the Director, so every approved plan step now runs the coding pipeline.
- e2e: the e2e DB persists across `up`; if `s08` times out in its last axe scan, run `e2e-stack.sh down` then `up --no-build`.
- Deploying S16-S22 needs migrations 0011-0016 (0016 = S22), an API image rebuild and a worker restart. After deploy check once: a real plan
  shows a Codex critique; one coder task shows `run.step` lines on Activity (else record a real stream, fix `StepTracker`).

## Phase G (headless): plan `docs/state/plans/headless-plan.md` (D-054, D-055); S17-S21 done (records in slices/).
- Run slices in order; each reads only its own section + the plan section it names. No redeploy inside a slice.
- Docker builds fail DNS inside compose (host DNS works). For e2e after a web/ or app/ change:
  `docker build --network host -t aiorg-e2e-api .` then `bash scripts/e2e-stack.sh up --no-build`.
- E2E specs must not leave `running` tasks with a run older than 60 s (the worker restarts itself on orphans). Seed rows that start
  now and delete them in `afterEach` (see web/e2e/s18.spec.ts).
- Flaky under load: `tests/unit/test_sandbox.py::test_coder_network_cannot_reach_host_loopback` (`-n 4`); e2e timing waits in
  `s05b` (30 s limit) and `s08` (edge pulse), both pass alone.

## State 2026-12-16: S00 to S15 done and DEPLOYED; S16 to S22 merged, not deployed.
- Live: everything on main up to S15; DB at migration 0010; worker runs main.
- Project verdict PARTIAL (docs/FINAL_REPORT.md).

## Open findings (FINAL_REPORT)
- F3 S04 H1/H2 timing items (accept or fix).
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
- Pydantic Field: use `Field(default=..., ge=...)` (positional default trips mypy). Secrets status (names only): /srv/aiorg/artifacts/secrets-status.txt. Founder gates: docs/state/FOUNDER_GATES.md.
- Don't run `sudo` (beyond D-036 lines) or read /srv/aiorg/secrets. Don't answer a founder gate yourself.
