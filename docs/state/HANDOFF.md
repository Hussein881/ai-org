# HANDOFF (state carried between fresh sessions; keep ≤60 lines; overwrite, don't append)

## NEXT: S15 (post-deploy fixes, D-053). DEPLOYED 2026-12-15 23:06 UTC: live DB at 0010, worker runs main.
- Live E2E (supervisor): reads, chat, CEO plan -> Board -> approval, engineering pipeline (real coder + QA), corrections,
  stop/resume, weekly review all WORK. Broken: non-CEO plan steps echo; chat can't cite backups/health; stats-only claims repeat.
- Do not restart the worker or redeploy from a slice session; the supervisor deploys after merge.

## S14 DONE 2026-12-15 `[x]` (record slices/S14.md). All slices done; project verdict **PARTIAL** (docs/FINAL_REPORT.md)
- Built + reviewed (Claude r1 PASS_WITH_NOTES -> r2 PASS): scenario + negative tests (tests/integration/test_s14_scenario.py),
  "Final report" dashboard page (`/report`, `GET /api/system/report`, image ships docs/FINAL_REPORT.md), the report itself.
  Full pytest 1081 passed; Playwright 47 passed, 1 skipped.
- Why PARTIAL: S07-S13 are not deployed; 8 of 13 done slices closed with a failed/partial review; criteria 8, 9, 12 only partly provable.
- F1 (founder decision): an approved CEO plan's steps are `work` tasks and do not start the Director->coder->QA pipeline;
  only a request addressed to the Engineering Director does. F3: S04 H1/H2 etc. still open (post-implementation-checks.md).

## Founder next actions (order in the report)
1. Deploy: (1) `sudo -n systemctl stop aiorg-worker.service` (2) back up the DB, then `docker compose up -d --build` (applies 0006-0010,
   ships the report) (3) `sudo -n systemctl start aiorg-worker.service`. Never migrate while the old worker runs. RUNBOOK §4.
2. Decide F1; knowingly confirm D-050; set `AIORG_CEO_LIVE_REPLY=true` on the worker if wanted (chat, corrections, weekly review).
3. `claude auth login` before 2026-12-18..21 (CLI sign-in expires).
4. Phone check over Tailscale, outside-in port scan, one live chat/plan/coding task; run the ledger query from the report.
5. Notification setup (postponed 2026-11-30): NOTION_FOUNDER_USER_ID + NTFY_* in /srv/aiorg/secrets/notify.env, restart worker, Settings.

## Facts the next session needs
- Nothing pushed. Tags phase-a..d-done local only. Notion milestone page not written (outward-facing).
- The live worker runs from this working tree on **main**; a session on a slice branch must not restart it and must switch back to main.
- Dashboard: http://100.66.205.39:8000 (Tailscale only). Laptop: `ssh -N -L 18000:100.66.205.39:8000 aiorg@100.66.205.39`.
- Firewall (G8) applied: inbound only SSH + Tailscale; anything run as aiorg that dials 100.66.205.39 or 172.x is refused (use 127.0.0.1).
- Full pytest `bash scripts/test-db.sh -q -n 4` ~8 min; e2e `scripts/e2e-stack.sh up` then `test` ~8 min (serves a built image: `up` again after code changes).
- Shell: one command per call; `$?`, `&&` chains and heredocs get blocked; use Edit/Write for files.
- Secrets status (names only): /srv/aiorg/artifacts/secrets-status.txt. Founder gates: docs/state/FOUNDER_GATES.md. Worker log: /srv/aiorg/artifacts/logs/aiorg-worker.log

## Do not
- Don't run `sudo` (beyond D-036 lines) or read /srv/aiorg/secrets. Don't answer a founder gate yourself.
