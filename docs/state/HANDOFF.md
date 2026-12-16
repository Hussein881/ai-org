# HANDOFF (state carried between fresh sessions; keep ≤60 lines; overwrite, don't append)

## NEXT: supervisor deploys S15 (merged to main 2026-12-16, NOT deployed). No new slice is queued.
- Deploy: no migration (DB stays at 0010). (1) `sudo -n systemctl stop aiorg-worker.service` (2) `docker compose up -d --build`
  (API image ships the task-page Output section) (3) `sudo -n systemctl start aiorg-worker.service`. RUNBOOK §4.
- After deploy, live check: approve a small plan -> a non-CEO step's task page shows Output with a model reply;
  chat "When was the last backup taken?" cites the backup event. Watch the API fuel gauge (cost note below).

## S15 DONE 2026-12-16 `[x]` (record slices/S15.md). Review: r1 FAIL -> r2 PASS_WITH_NOTES -> r3 PASS (Claude Opus 5.5 subagent)
- Non-CEO `work` tasks (approved plan steps) now make one real model call (role card, purpose `work` -> role's own route,
  800 tokens, text only, no tools/tasks/pipeline; F1 unchanged). CEO keeps its one-line ack. No reply gateway -> echo.
  Secret task or role without a model route -> failed_execution, nothing sent. Empty reply -> failed_qa.
- Chat snapshot cites last backup / restore test (`event:` refs), health snapshot and worker heartbeat (`stats:health`,
  `stats:worker`); odd stored values never break chat. Stats-only claims keep the model's text when vouched, else the stats
  line; exact repeats dropped (bead4489 fixed). Existing grounding tests unchanged.
- Task page: new **Output** section (model reply + provider/model, or "did no work" note for an echo).
- Full pytest 1114 passed; Playwright 51 passed, 1 skipped. Lows accepted (D-043) in plans/post-implementation-checks.md.
- Cost: engineering-director route lists paid anthropic_api (Sonnet) first; each approved step <= 800 output tokens when
  AIORG_CEO_LIVE_REPLY=true (run-worker.sh defaults it to true). API caps: $1/day soft, $30/month hard.

## Project status: verdict PARTIAL (docs/FINAL_REPORT.md, from S14; not regenerated for S15)

## Founder next actions
1. Deploy S15 (above). Decide F1 (plan step -> engineering pipeline); knowingly confirm D-050.
2. `claude auth login` before 2026-12-18..21 (CLI sign-in expires).
3. Phone check over Tailscale, outside-in port scan, ledger query from the report.
4. Notification setup (postponed 2026-11-30): NOTION_FOUNDER_USER_ID + NTFY_* in /srv/aiorg/secrets/notify.env, restart worker.

## Facts the next session needs
- Nothing pushed. Tags phase-a..d-done local only. Notion milestone page not written (outward-facing).
- The live worker runs from this working tree on **main**; a session on a slice branch must not restart it and must switch back to main.
- Dashboard: http://100.66.205.39:8000 (Tailscale only). Laptop: `ssh -N -L 18000:100.66.205.39:8000 aiorg@100.66.205.39`.
- Firewall (G8) applied: anything run as aiorg that dials 100.66.205.39 or 172.x is refused (use 127.0.0.1).
- Full pytest `bash scripts/test-db.sh -q -n 4` ~11 min; e2e `scripts/e2e-stack.sh up` then `test` ~9 min (rebuild after code changes).
- Shell: one command per call; `$?`, `&&` chains, loops and heredocs get blocked; use Edit/Write for files; lint via `uv run ruff|mypy`.
- Subagents get blocked on compound shell commands: run test commands directly.
- Secrets status (names only): /srv/aiorg/artifacts/secrets-status.txt. Founder gates: docs/state/FOUNDER_GATES.md.

## Do not
- Don't run `sudo` (beyond D-036 lines) or read /srv/aiorg/secrets. Don't answer a founder gate yourself.
