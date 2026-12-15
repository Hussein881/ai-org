# HANDOFF (state carried between fresh sessions; keep ≤60 lines; overwrite, don't append)

## S09 IN PROGRESS (branch slice/S09-engineering-pipeline, WIP commit 25c42fd; plan in slices/S09.md)
Built (untested beyond a manual probe): app/engineering/{sandbox,workspace,pipeline,fake_coder}.py, gateway
`workspace=` (coder role only, ClaudeCli tools mode), migration 0008 (qa_reviews, tasks.parent_id), QA gate in
tasks.transition (kind code), founder->engineering-director = kind `engineering`, echo.finish dispatch, governance
rows, fixtures/toy_repo, settings (workspaces_dir, fake_coding, coder_*). Remaining, in order:
1. MUST FIX (security hook, valid): sandbox binds ~/.claude rw -> coder could plant hooks/settings that build
   sessions run unsandboxed. Use `--ro-bind ~/.claude` + throwaway writes (`bwrap --tmp-overlay` if supported, else
   per-run temp config dir), a temp COPY of ~/.claude.json; keep hidden dirs. Coder sees CLI creds: document.
   Try slirp4netns `--disable-host-loopback` for the coder's network (else residual risk, D-050). Cap tree size
   (`git ls-tree -r -l` sum ≤50 MB) after fetch, before diff/archive.
2. Add D-050 to DECISIONS (bwrap instead of aiorg-coder: no sudo; optional founder root step in slice record).
3. Tests (tests/integration/test_engineering.py + tests/unit/test_sandbox.py): sandbox isolation (sibling ws,
   outside file, /srv/aiorg, build repo, /run/user, ro /usr, no net in tests), ClaudeCli workspace argv allowlist,
   WorkspaceRefused for non-coder role, fake coder: defective -> rejected -> repaired -> completed on branch;
   3 fails -> failed_qa never completed; question -> awaiting_info -> answer task -> ready -> done; completion
   without passing QA refused (transition + API); 0008 up/down. Fake provider scripts get `req.workspace`.
4. API task detail `engineering` block (branch, rounds: verdict/defects/tests/diff/reviewer, Q&A, parent/child),
   regen OpenAPI + `npm --prefix web run gen:api`, TaskDetailPage diff + verdict section, e2e spec
   (e2e-stack.sh: AIORG_FAKE_CODING=true, AIORG_WORKSPACES_DIR=var/e2e/workspaces), screenshots.
5. /review-slice, full suites once, merge, record. Founder: claude CLI sign-in expires 2026-12-18..21.

## Now
- Bootstrap: PARTIAL (2 items; see docs/state/bootstrap.md). Nothing pushed (no remote use yet)
- Done: S00-S05 `[x]` (S06 in Project backlog), tag phase-b-done. S05 live: daily briefing 06:30 UTC to Notion Inbox
- S05b `[x]` (review partial), S07 `[x]` via D-043 (Codex FAIL, 4 lows accepted). Merged; S07 not live (migration 0006)
- **S08 `[x]` merged 2026-12-15** (Claude reviewer r18 PASS_WITH_NOTES; full pytest 915 passed, e2e 29 + 1 skip).
  NOT live until the deploy below. Lows in plans/post-implementation-checks.md. Next: parallel pytest task, then S09.
- **New process (D-047, read CLAUDE.md):** full suites at most twice per slice; verify rounds review only the repair
  diff; pre-existing defects go to post-implementation-checks / S13; max 3 review rounds. S11 merged into S10.
- Full pytest: `bash scripts/test-db.sh -q -n 4` ~7 min (template DB per test + 4 workers), e2e ~6 min. Standing rule D-045
- **S08 deploy (founder, after merge), in this order. Never migrate while the old worker runs: it ignores the new
  dependency gates.** (1) `sudo -n systemctl stop aiorg-worker.service` (2) `docker compose up -d --build`
  (applies migrations 0006 + 0007, rebuilds the dashboard) (3) `sudo -n systemctl start aiorg-worker.service`.
  Once plans, messages or open requests exist, 0007 refuses to downgrade: back up the database before step 2
- The live worker (aiorg-worker.service) runs from this working tree, left on **main** (reviewed code). A session
  that checks out the S08 branch must not restart it, and switches back to main before it ends unless S08 merged.
  Main's code is already ahead of the live database (S07): do not restart the worker before deploying
- Dashboard: http://100.66.205.39:8000 (Tailscale IP only). Login = founder email in .env; password known only to the
  founder (reset: founder runs `uv run python -m app.cli set-password` over SSH, then `docker compose up -d`).
  Laptop: `ssh -N -L 18000:100.66.205.39:8000 aiorg@100.66.205.39`. Phone access failed 2026-11-30 (Tailscale app
  likely not connected). The running image predates S05b. No public Funnel (not asked for)

## Founder notification setup (postponed 2026-11-30; remind at the end of each slice until done)
- Add NOTION_FOUNDER_USER_ID + NTFY_URL/NTFY_TOPIC[/NTFY_TOKEN] to /srv/aiorg/secrets/notify.env,
  `sudo -n systemctl restart aiorg-worker.service` (after the deploy above), then Settings: enable "push action items
  to ntfy", "Send a test alert", set timezone (briefings use UTC until then). Notion @-mention did not notify (S05)

## Build runner and gates
- Runner v2 + aiorg-notify installed by the founder (D-039); slices run headless via build-runner.service
- Gates removed (D-040): don't stop for founder decisions; take the smallest option within AUTONOMY limits and record it
- A test that runs a `claude_cli` step must stub `systemctl`: the gateway pauses it while build-runner is active

## Later
- docs/state/plans/post-implementation-checks.md: S04 items (H1 stop fence, H2 watcher restart, M8 first),
  S05 + S07 residuals. Re-check before S14
- Founder priorities (constitution): React dashboard creator, easy create/delete of specialists: no slice yet

## Facts the next session needs
- Root setup: scripts/bootstrap/root-setup.sh (founder runs with sudo). Claude: only the D-036 sudo lines
- Secret status (names, SET/EMPTY only): /srv/aiorg/artifacts/secrets-status.txt
- Founder decisions: docs/state/FOUNDER_GATES.md. Worker log: /srv/aiorg/artifacts/logs/aiorg-worker.log
- Tests: `bash scripts/test-db.sh <pytest args>`; never two pytest runs at once (shared DB). pre-commit ruff is
  stricter than `uv run ruff`. API types: `uv run python -m scripts.gen-openapi artifacts/openapi.json`, then
  `npm --prefix web run gen:api`
- e2e: `scripts/e2e-stack.sh up` / `test` / `down` (compose project aiorg-e2e, API 8001, PG 55434, fake worker)
- Codex review: `codex exec --sandbox read-only "<prompt>" < /dev/null` (stdin must be closed)

## Do not
- Don't run `sudo` (beyond D-036 lines) or read /srv/aiorg/secrets. Don't answer a founder gate yourself.
