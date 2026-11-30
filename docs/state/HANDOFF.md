# HANDOFF (state carried between fresh sessions; keep ≤60 lines; overwrite, don't append)

## Now
- Bootstrap: PARTIAL (2 items; see docs/state/bootstrap.md)
- Phase B done: S03 + S04 `[x]` (founder-accepted deferral), merged to main, tag phase-b-done. Not pushed
- S05 `[x]` merged (af79a9e), live since 2026-11-28 21:52 (epoch 11): daily briefing 06:30 UTC, Notion Inbox
  delivery working. Next slice: S07 (Chat with the organization)
- The live worker (aiorg-worker.service) runs from this working tree (main)

## Last session (S05)
- Review: Codex FAIL x3 -> 3 repair rounds (3rd approved by founder) -> final PASS_WITH_NOTES. Partial (find-bugs
  stand-in = reviewer subagent). Details + residuals: docs/state/slices/S05.md
- Live: briefings by scheduler on 29 and 30 Nov (QA pass, sent to Notion); test alert page written
- Founder: Notion page arrived but NO phone notification from the mention
- e2e: run serially (`--workers=1`): worker.spec's "Stop everything" cancels tasks.spec's task in parallel runs
- Test DB URL: user postgres on 127.0.0.1:55433, password from `docker inspect aiorg-testpg` (test-only container)

## Earlier (S04)
- S04 escalation repair (fable; session also reported opus-5-5) fixed most findings; Codex verification FAIL
- Founder: "Mark this as post implementation check and continue unless it affects functionality."
  Open items -> docs/state/plans/post-implementation-checks.md (re-check before S14; none breaks normal use)
- E2E 16 pass/1 skip/1 flaky (passed on rerun). Live API rebuilt, worker restarted, health 200

## In progress: build runner fix (founder asked for hands-free slices, 2026-11-27)
- Branch slice/S00-runner-fix, worktree .claude/worktrees/runner-fix. Tier T2. NO code changed yet
- Plan: docs/state/plans/S00-runner-fix-plan.md (on that branch). Codex plan review round 1 FAIL, items listed
  at the end of the plan. Next: revise plan (code-architect, opus) -> Codex re-review -> implement -> review
- Critical: runner can't parse annotated headers (S01-S04), so today it would never start S05
- Then founder: add NOTION_FOUNDER_USER_ID to notify.env, `sudo bash scripts/ops/install-units.sh`
- Until then slices run by hand: S07 is next

## Post-implementation checks (deferred, founder decision)
- docs/state/plans/post-implementation-checks.md: H1 stop fence, H2 watcher restart, M8 maybe-sent requeue first
- Founder priorities in the draft constitution: React dashboard creator, then easy create/delete of
  specialists: no slice covers these yet (plan via Project backlog after the core org)

## Facts the next session needs
- Root setup: scripts/bootstrap/root-setup.sh (founder runs with sudo). Claude never uses sudo beyond D-036
- Secret status (names, SET/EMPTY only): /srv/aiorg/artifacts/secrets-status.txt
- Founder decisions: docs/state/FOUNDER_GATES.md. Worker log: /srv/aiorg/artifacts/logs/aiorg-worker.log
- Tests: postgres:17-alpine `aiorg-testpg` on 127.0.0.1:55433, AIORG_TEST_DATABASE_URL
- e2e: compose project aiorg-e2e with its own env file (127.0.0.1, API 8001, PG 55434) plus a fake-mode host
  worker against it; clear its model_usage first (5h call limit). LD_LIBRARY_PATH=~/.local/pwlibs/root/usr/lib/x86_64-linux-gnu

## Open issues / blockers
- None blocking S05. Post-implementation checks (plans/post-implementation-checks.md) before S14
- DEFERRED: build runner (slices/S00.md); installed units stale; keep stopped. Optional bubblewrap

## Founder decisions pending
- Founder to-do (S05): NOTION_FOUNDER_USER_ID + NTFY_URL/NTFY_TOPIC in notify.env, restart worker, then
  Settings: enable ntfy for action items, send a test alert, set timezone.
- G1, G3 (ACCEPT-DEFAULTS), G4 (FINAL) answered. G5 and G6 (only with P2/P-4), G7 backups. G2 N/A.

## Do not
- Don't run `sudo` (beyond D-036 lines) or read /srv/aiorg/secrets.
- Don't answer a founder gate on the founder's behalf.
