# HANDOFF (state carried between fresh sessions; keep ≤60 lines; overwrite, don't append)

## Next: S20 CONTINUE on branch `slice/S20-loop-proof-pipeline` (not main), marker `[~]`.
- Session 2 (2026-12-16) implemented everything and the targeted tests pass (279). Last commit f490a2a. Record:
  `docs/state/slices/S20.md` (plan with ⚠ deviations, files, speed record).
- Remaining, in order: (1) `/review-slice` round 1 on `main...HEAD` (T2, acceptance in TASKS.md S20). Tell the reviewer
  about the deviations: QA has NO unittest tool (forged-result risk), no `git diff --check`, the 30% call target is not
  met on S14 (7→7). (2) Fixes + verify rounds. (3) Full pytest once (`bash scripts/test-db.sh -q -n 4`). (4) Playwright
  once: `docker build --network host -t aiorg-e2e-api .`, then `bash scripts/e2e-stack.sh up --no-build`, then `test`
  (new web/e2e/s20.spec.ts seeds a failed_qa code task with a verify round). (5) Merge, set `[x]`, record.
- F1 side effect: the CEO can only assign the Director, so every approved plan step now runs the coding pipeline.

## S19 DONE 2026-12-16 (merged to main, not deployed; record slices/S19.md).
- The Claude CEO drafts a plan, the Codex CoS critiques it (falling back to Claude sonnet, labelled "same-vendor"), and the CEO
  finalises it with a mark per point. Stored in `deliberations` (migration 0013). Shown on the task's Deliberation tab and on the
  `/usage` effectiveness card, plus one weekly line. `ceo.plan` uses the paid API only as overflow (D-055,
  `overflow_only` in model_policy.yaml). `Gateway.complete(deadline=)` caps fallback attempts.
- Review: Claude r1 PASS_WITH_NOTES, r2 PASS_WITH_NOTES; 2 lows accepted (post-implementation-checks).
  Full pytest 1429 passed; Playwright 71 passed, 1 skipped. e2e stack UP at S19 final code.
- Deploying S16-S19 needs migrations 0011, 0012 and 0013, an API image rebuild and a worker restart. After deploy, check once
  that a real plan shows a Codex critique (the codex_cli reply shape is faked in CI).

## Previous: Phase G (headless), S18 done 2026-12-16 (merged to main, not deployed).
- Founder approved the headless plan (`docs/state/plans/headless-plan.md`; D-054, D-055). Run slices in order;
  each reads only its own section + the plan section it names. Do not redeploy inside a slice (supervisor deploys the batch).
- S18 (slices/S18.md): Claude CLI stream-json → `run.step` events; `/activity` page; Org live states; `build_runs` (0012).
  S17 (slices/S17.md): Settings Autonomy/Budgets/Prompts; default headless; prompts versioned (0011).
  **After deploy check once:** run one coder task and confirm `run.step` lines on Activity (fixtures were written to the documented
  CLI shapes, not recorded live); if none, record a real stream and fix `StepTracker`.
- Docker builds fail DNS inside compose (host DNS works). For e2e after a web/ or app/ change:
  `docker build --network host -t aiorg-e2e-api .` then `bash scripts/e2e-stack.sh up --no-build`.
- E2E specs must not leave `running` tasks with a run older than 60 s (the worker restarts itself on orphans). Seed rows that start
  now and delete them in `afterEach` (see web/e2e/s18.spec.ts).
- Flaky under load: `tests/unit/test_sandbox.py::test_coder_network_cannot_reach_host_loopback` (`-n 4`); e2e timing waits in
  `s05b` (30 s limit) and `s08` (edge pulse), both pass alone.

## State 2026-12-16: S00 to S15 done and DEPLOYED; S16 to S19 merged, not deployed.
- Live: everything on main up to S15; DB at migration 0010 (S17 adds 0011, S18 0012, S19 0013); worker runs main.
- Run history wiped 2026-12-16 02:19 UTC after backup `20261216T021919Z`.
- Project verdict PARTIAL (docs/FINAL_REPORT.md).

## Open findings (FINAL_REPORT)
- F1 plan steps never start the coding pipeline (-> S20). F3 S04 H1/H2 timing items (accept or fix).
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
