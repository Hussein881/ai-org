# HANDOFF (state carried between fresh sessions; keep ≤60 lines; overwrite, don't append)

## Next: no open slice. S00 to S25 are all done (S06, S11 `[-]`). Deployed through S24; S25 merged, NOT deployed.
## S25 DONE 2026-12-17 (supervisor, founder request; slices/S25.md): role panel (Work, Plans+CoS exchange, Files+diffs,
  Messages, Log, About), `GET /api/roles/{slug}/workspace`, collapsible transaction log, bubbles in their own layer (no
  pulse). No migration, no config change. R1 PASS_WITH_NOTES (2 LOW, fixed). pytest 1583 (+1 load flake, passes alone),
  Playwright 84 + 2 skip. The e2e suite is serial (`--workers=1`); parallel runs fail on the shared fake worker.
## Deploy 2026-12-17 14:25 UTC (S24, founder said "deploy"; RUNBOOK §4): backup `20261217T142349Z`; rehearsal OK
  (0016, rollback OK, 6375 rows); rehearsed image re-tagged `ai-org-api:latest`; rollback image `ai-org-api:pre-deploy`
  (= Phase G). API healthy, `/api/messages/thread` live (401 without login), worker restarted (epoch 18).
## S16 to S24 DEPLOYED (S24 2026-12-17 above; Phase G 2026-12-16, backup `20261216T193310Z`, DB at 0016). Records in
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
2. Push `main` and tags to origin once by hand (proves the key; plan H0). Accept or schedule F3 and F5.
3. Phone check over Tailscale; outside-in port scan; off-machine backup destination.
4. Notification setup: NOTION_FOUNDER_USER_ID + NTFY_* in /srv/aiorg/secrets/notify.env, restart worker.

## Facts the next session needs
- Nothing pushed: main is ahead of origin. Tags phase-a..d-done local only.
- The live worker runs from this working tree on **main**; a session on a slice branch must not restart it.
- New code reaches the live stack only through RUNBOOK §4.
- Dashboard: http://100.66.205.39:8000 (Tailscale only). Firewall (G8): as aiorg use 127.0.0.1.
- Full pytest `bash scripts/test-db.sh -q -n 4` ~13 min; e2e `scripts/e2e-stack.sh up` then `test` (serial) ~14 min.
- Concurrent pytest runs share DB names: give a second run `-n 1`.
- Docker builds fail DNS inside compose: `docker build --network host -t aiorg-e2e-api .`, then `up --no-build`.
- E2E: no `running` task with a run older than 60 s (worker restarts); `events` rows can't be deleted.
- Flaky under load: sandbox `test_coder_network_cannot_reach_host_loopback`; `s05b`/`s08` timing waits.
- Shell: one command per call; `$?`, loops, heredocs, sed -i, pkill, env-prefixed commands get blocked; lint `uv run ruff|mypy`.
  Regenerate API types: see `scripts/gen-openapi.py` then `npm --prefix web run gen:api`.
- Pydantic: `Field(default=..., ge=...)`. Secrets status (names only): /srv/aiorg/artifacts/secrets-status.txt.
- Don't run `sudo` (beyond D-036 lines) or read /srv/aiorg/secrets. Don't answer a founder gate yourself.
