# HANDOFF (state carried between fresh sessions; keep ≤60 lines; overwrite, don't append)

## Next: no open slice. S00 to S25 are all done (S06, S11 `[-]`). Everything on main is DEPLOYED (DB at 0016).
## 2026-12-17 ~23:00 UTC installer for others (founder: "prepare a install script ... push it" to ai-org):
  - `scripts/install.sh` + `docs/INSTALL.md` (fresh Ubuntu -> running org), README for outside readers. Reviewed
    (Opus, fresh context): R1 FAIL (2 serious, fixed), R2 PASS_WITH_NOTES. Fresh-machine run NOT tested (no VM/root).
  - Study-tracker request cancelled (backup `20261217T225650Z`), workspaces + `sites/` + 5 spec tests removed. Known gap,
    founder said leave it: coding tasks can't install npm packages; a failed step stops a plan with no auto-recovery.
## 2026-12-17 17:00 UTC deploy of S25 + full data reset (founder: "deploy it and clean all old data"):
  - Deploy (RUNBOOK §4): backup `20261217T165837Z`, rehearsal OK, rehearsed image re-tagged `ai-org-api:latest`,
    rollback image `ai-org-api:pre-deploy` (= the S24 image). `/api/roles/{slug}/workspace` live.
  - Reset after backup `20261217T170405Z` (restore = RUNBOOK §3): TRUNCATE of events, audit_log, tasks, plans, runs,
    qa_reviews, deliberations, approvals, messages, alerts, outbox, briefings, chat, weekly_reviews, build_runs; job
    queue emptied (periodic schedule kept, job_id nulled). Kept: users, roles, role_versions, prompts, settings, repos,
    constitution, policies, provider_quota, and today's 23 model_usage rows (so today's budget limits still count).
    Append-only triggers on events/audit_log untouched (TRUNCATE is not a row delete). Task clones removed from
    /srv/aiorg/workspaces (kept `_repos`, `_deploy`). Test stack down, old images and 20 GB build cache pruned.
## S25 DONE 2026-12-17 (slices/S25.md): role panel (Work, Plans+CoS exchange, Files+diffs, Messages, Log, About),
  collapsible transaction log, bubbles in their own layer (no pulse). R1 PASS_WITH_NOTES; pytest 1583 (+1 load flake),
  Playwright 84 + 2 skip. The e2e suite is serial (`--workers=1`); parallel runs fail on the shared fake worker.
## S16 to S24 DEPLOYED (S24 2026-12-17 14:25 UTC; Phase G 2026-12-16, backup `20261216T193310Z`). Records in
  slices/S16.md..S24.md. Lessons from the 2026-12-16 paid-API incident (747 calls, $3.88): the worker reads config from
  this tree, so never merge config ahead of its code; the $1/day API limit is soft. The worker pushes main nightly
  (`AIORG_GIT_PUSH_ENABLED=false` stops it). A stuck task with an unknown model outcome is dead-lettered (S13).

## S21 DONE (merged, not deployed; slices/S21.md)
- Repo registry (migration 0015), bare cache + task clone, install via CONNECT proxy, PR or local-merge + D-055
  self-deploy with rollback, `aiorgctl import-slices`.
- An ai-org merge the live tree can't take lands on `org/main`; with auto-deploy off, merge it by hand before committing
  to main, or new ai-org tasks hit "diverged".
- Follow-up root step (after one imported slice ran end to end): `sudo systemctl disable --now build-runner.service`.
- Live smoke: `bash scripts/test-db.sh -m live tests/integration/test_s21_live.py -q -s` (uses CLI quota).

## Project verdict PARTIAL (FINAL_REPORT.md). The org runs plans headless by default (D-054); Settings > Autonomy.

## Open findings
- F3 S04 H1/H2 timing items (accept or fix). F5 chat name check rejects "Your" -> fallback. Low.
- F6 engineering-director route uses paid anthropic_api first (S17 route override can reorder it).
- post-implementation-checks: AlertBell label "100 unread" vs "99+"; S23 lows.

## Founder next actions
1. `claude auth login` before 2026-12-18..21 (CLI sign-in expires). After the deploy run `claude auth status` once.
2. Accept or schedule F3 and F5 (the worker already pushes main to origin; origin/main = main on 2026-12-17).
3. Phone check over Tailscale; outside-in port scan; off-machine backup destination.
4. Notification setup: NOTION_FOUNDER_USER_ID + NTFY_* in /srv/aiorg/secrets/notify.env, restart worker.

## Facts the next session needs
- The worker pushes main (and tags) to origin on its ops tick; origin/main matched main on 2026-12-17.
- The live worker runs from this working tree on **main**; a session on a slice branch must not restart it.
- New code reaches the live stack only through RUNBOOK §4.
- Dashboard: http://100.66.205.39:8000 (Tailscale only). Firewall (G8): as aiorg use 127.0.0.1.
- Full pytest `bash scripts/test-db.sh -q -n 4` ~13 min; e2e `scripts/e2e-stack.sh up` then `test` (serial) ~14 min.
- Concurrent pytest runs share DB names: give a second run `-n 1`.
- Docker builds fail DNS inside compose: always `docker build --network host`; e2e: `-t aiorg-e2e-api .` then `up --no-build`.
- E2E: no `running` task with a run older than 60 s (worker restarts); `events` rows can't be deleted.
- Flaky under load: sandbox `test_coder_network_cannot_reach_host_loopback`; `s05b`/`s08` timing waits.
- Shell: one command per call; `$?`, loops, heredocs, sed -i, pkill, env-prefixed commands get blocked; lint `uv run ruff|mypy`.
  Regenerate API types: see `scripts/gen-openapi.py` then `npm --prefix web run gen:api`.
- Pydantic: `Field(default=..., ge=...)`. Secrets status (names only): /srv/aiorg/artifacts/secrets-status.txt.
- Don't run `sudo` (beyond D-036 lines) or read /srv/aiorg/secrets. Don't answer a founder gate yourself.
