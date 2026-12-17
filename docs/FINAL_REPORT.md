# Final Engineering Report
Generated in S14 on 2026-12-15 from `docs/state/slices/*.md`, the test logs, the review files and `docs/state/plans/post-implementation-checks.md`. **Updated 2026-12-16** (supervisor) after the deploy, slice S15 and two live end-to-end runs. Anything not measured says NOT RUN or NOT COLLECTED. Nothing here comes from memory.
Note: the raw test logs and review files under `artifacts/` (not in git) were deleted in the 2026-12-16 clean-up the founder asked for. The numbers quoted here are also recorded in each slice record.

**Update 2026-12-17 (supervisor):** Phase G (S16 to S25) is done and DEPLOYED: everything on `main` runs live, database at migration 0016, last deploy 2026-12-17 17:00 UTC (backup `20261217T165837Z`, rehearsal OK). Each of S16 to S25 records its review verdict (Claude reviewer, D-048) and full-suite results in `docs/state/slices/S16.md` to `S25.md`. The founder asked for a second fresh start: all run history was wiped again after backup `20261217T170405Z` (see HANDOFF). The S00 to S15 text below is kept as written; where it says "S00 to S15 deployed" or "migration 0010", read the line above.

## Executive result
**Overall acceptance: PARTIAL.** The code on `main` passes every automated check named in this report and runs live on the Lenovo. Live end-to-end runs with real models passed for chat, planning, Board review, approval, plan steps, the coding pipeline, corrections, emergency stop and the weekly review. It is not COMPLETE because of review gaps in early slices and acceptance items that are only partly provable (see Final verdict).

- Deployment status: **DEPLOYED.** Everything on `main` (S00 to S15) runs live since 2026-12-16 00:26 UTC; database at migration 0010. Both deploys followed `docs/RUNBOOK.md` §4 (backup, rehearsal on a copy ending `REHEARSAL OK`, then the live deploy).
- Slices done: 14 (S00 to S05, S05b, S07 to S10, S12, S13, S15; S11 was merged into S10). S06 is deferred by decision and is not mandatory. S14 is this report. Six passed an independent review in full (S08, S09, S10, S12, S13, S15). S05 passed a Codex review but is marked partial (its find-bugs check was a same-vendor stand-in). Seven are done with a failed or partial review (S00, S01, S02, S03, S04, S05b, S07), each recorded below.
- Phases done (local git tags, nothing pushed): A, B, C, D. Phase E (hardening, audit) and Phase F (post-deploy fixes, S15) are done.
- Largest open issues: (1) an approved CEO plan does not start the coding pipeline (finding F1); (2) open items from the S04 review (H1, H2) are unfixed; (3) no real-iPhone or outside-in port-scan check has been recorded.
- Live history: the founder asked for a fresh start on 2026-12-16; all run history (tasks, events, chat, plans, briefings, alerts, usage) was wiped after a backup (set `20261216T021919Z`, restore test passed). Login, role cards, constitution and settings were kept.

## What the founder can use today (live)
- Chat with the organization: **working.** Real model replies with cited records, including backups, restore tests, health and worker status (live runs 2026-12-15 and 2026-12-16). Known false positive: F5.
- CEO plan, Board review and founder approval: **working.** Live: the CEO planned, the Board agreed with notes, the founder approved.
- Plan steps: **working (text only).** Each approved step gets one real model reply from its role, shown in the task page's Output section (S15). A step never starts the coding pipeline (F1).
- Engineering pipeline (Director, sandboxed coding worker, QA): **working.** Live run 2026-12-15: Claude Sonnet wrote the change in the sandbox, Codex QA passed it in round 1. Works only on the built-in practice repository (Python).
- Corrections, policies and the weekly review: **working.** Live: a correction became a policy rule within seconds; a weekly review was written.
- Status briefing: **working.** Daily 06:30 UTC to the dashboard and the Notion Inbox, with evidence links per item.
- Dashboard (org chart, tasks, approvals, failed tasks, emergency stop, fuel gauges, Today page, final report): **working.** All 23 API pages answered 200 on live data; stop and resume tested live.
- Backups, System health page, runbook, rollback: **working.** Nightly backups and weekly restore tests run live; rollback rehearsed before each deploy.
- Add-a-department flow: **working in tests.** A department's roles stay inactive until their own build slice.
- Notifications to the phone (ntfy) and Notion mentions: **not delivered.** The founder postponed the setup on 2026-11-30.
- Projects in the backlog (D-038): not in scope, not built.

## Scope and delivery (per slice)
Reviewer names are as recorded in each slice record. "Codex" is `gpt-6.2-sol` (or `gpt-6.3-astra` for S08 r7 to r12), cross-vendor. "Claude reviewer" is Opus 5.5 in a fresh context, same vendor (D-048 dropped Codex on 2026-12-15).

- **S00 Preflight, T1.** Done by founder override with review FAIL x4 (Codex). The runner rewrite was not independently re-reviewed afterwards.
- **S01 Walking skeleton, T1.** Done, review partial (Codex R3 FAIL, items fixed, not re-reviewed). Cookie `Secure` flag is off by founder decision (plain http over Tailscale).
- **S02 Tasks and events, T1.** Done, review partial (Codex R3 FAIL, last fixes not re-reviewed). Accepted: the live event stream can skip or repeat one event across a reconnect.
- **S03 Model gateway, T2.** Done (merged with S04). Codex R3 FAIL, repair budget exceeded: review partial. Live calls recorded for five providers.
- **S04 Durable worker, T2.** `[x]` with review verdict **FAIL** and a founder-accepted deferral. Kill -9 at four points, reboot test passed. Open items H1, H2 and others remain in `post-implementation-checks.md`.
- **S05 Constitution, briefing, alerts, T1.** Done, Codex PASS_WITH_NOTES after 3 repair rounds; the find-bugs stand-in was the same-vendor reviewer.
- **S05b Dashboard refresh, T1.** Done, review partial: Codex FAIL (7 items, fixed), same-vendor reviewer PASS_WITH_NOTES.
- **S06.** Deferred (backlog). Not mandatory.
- **S07 Chat, T1.** Done under D-043: Codex round 5 **FAIL** with 4 low defects accepted.
- **S08 CEO planning, Board, chain of command, T2.** Done: Codex rounds 1 to 13, then Claude reviewer rounds 14 to 18, round 18 PASS_WITH_NOTES (rounds 16 to 18 over the cap by supervisor exception).
- **S09 Engineering pipeline, T2.** Done: Claude reviewer R1 FAIL (1 serious, fixed), R2 PASS_WITH_NOTES. The sandbox is unprivileged bubblewrap (D-050).
- **S10 Policies and corrections (S11 merged in), T1.** Done: Claude reviewer R1 PASS_WITH_NOTES, R2 PASS.
- **S12 Registration flow, T1.** Done: Claude reviewer R1 PASS_WITH_NOTES (7 lows), R2 PASS.
- **S13 Hardening, backups, T2.** Done: Claude reviewer R1 FAIL (1 serious, fixed), R2 PASS_WITH_NOTES. Founder applied the firewall script (G8).
- **S14 Final audit, T1.** This report. Claude reviewer r1 PASS_WITH_NOTES, r2 PASS.
- **S15 Post-deploy fixes, T2 (D-053).** Plan steps for every role make one real model call; chat cites backup, restore-test, health and worker records; stats-only claims keep the model's text. Claude reviewer R1 FAIL (1 serious: task page showed no output, fixed), R2 PASS_WITH_NOTES, R3 PASS. Full pytest 1114, Playwright 51 passed, 1 skipped.

## Scenario results (S14, fake providers)
`tests/integration/test_s14_scenario.py`: real database, real chain of command, real sandbox and real git; each assertion reads the ledger, the audit log or the stored rows.
- Full scenario, `test_request_to_briefing_is_traceable_end_to_end`: PASS (request, plan, Board, approval, step; Director, coder, QA rejection, repair, pass; briefing items resolve to rows; ledger rows equal provider calls).
- Negatives, all PASS: approval denied; quota exhausted; provider outage (and Board outage hands the decision to the founder); chain-of-command violations refused and audited; no self-certification of code tasks; worker crash (`test_worker_crash.py`, `test_worker_repair.py`).

## Live end-to-end runs (2026-12-15 and 2026-12-16)
Driven through the real API code inside the API container against the live database (auth bound to the founder account), with the live worker and real models.
- Run 1 (after the S07 to S14 deploy): 23 API pages 200; chat reply with refs; CEO plan (Codex) -> Board agree -> approval -> step; engineering request -> coder (Claude Sonnet, sandbox) -> QA (Codex) pass; correction -> policy v1; stop/resume; weekly review. **Failed:** the plan step finished as an echo (no model call); chat could not answer "When was the last backup taken?" and repeated one stats line four times. Fixed by S15.
- Run 2 (after the S15 deploy): chat answered the backup question from two cited backup events and the disk/worker question from health lines; the approved step (Engineering Director) produced a real checklist via `anthropic_api` Sonnet (1,568 in / 654 out tokens, about 1 cent). **All three S15 fixes verified live.**

## Acceptance criteria (VALIDATION.md, 13 items)
1. Permissions: **VERIFIED.** Only the coding worker gets tools and a workspace; denials are audited.
2. Chain of command: **VERIFIED.** Disallowed messages rejected; escalations need evidence; rate-limited.
3. Isolation: **VERIFIED WITH EXCEPTIONS.** Secrets directory, sibling clones, build repo and Docker socket unreachable from the sandbox. Exceptions: the coder can read its CLI sign-in (D-050, founder to confirm); LAN/Tailscale/host reach is closed by the host firewall (G8, self-test PASS), not checked from outside.
4. Durability: **VERIFIED for tasks.** Restart and `kill -9` tests; live reboot test (2026-11-26); worker restarts during both deploys recovered cleanly.
5. Idempotency: **VERIFIED WITH EXCEPTIONS.** A possibly-sent model call is never resent. Open: ntfy has no idempotency key.
6. Traceability: **VERIFIED through the API and database**; the browser path is covered piecewise by Playwright specs.
7. No self-certification: **VERIFIED for code tasks** (QA-gated). Other kinds complete on a deterministic check record.
8. Quota and budget: **PARTIAL.** Exhausted envelopes stop and queue. Paid use (`anthropic_api`, key set and used live) is not gated per use: $30/month hard cap, $1/day soft limit.
9. Data routing: **VERIFIED by routing tests and by provider.** A ledger audit by data class is not possible (F2).
10. Founder authority: **VERIFIED live.** A correction created a policy version within seconds; approvals gate every plan.
11. Failure safety: **VERIFIED.** Timeout, outage, crash and QA rejection end in visible states.
12. Usability: **PARTIAL.** Playwright at desktop and phone sizes, light and dark, axe clean, no console errors; emulated viewports, not a recorded iPhone check.
13. Backups: **VERIFIED.** Live backups restore-tested (latest: set `20261216T021919Z`, 34 tables, 1,361 rows).

## Findings
- **F1 (design gap, medium).** Approved plan steps are `work` tasks: they get a written reply (S15) but never start the Director -> coder -> QA chain; only a request addressed to the Engineering Director does. Joining them lets model-written text start coding work: a founder decision.
- **F2 (low).** The ledger stores `data_class` as `public`, so criterion 9 cannot be audited from that column.
- **F3 (pre-existing, from S04, open).** H1 (outcome can commit just after an emergency stop), H2 (stale-watcher restart can stall after a database failure), items 4 to 9 in `post-implementation-checks.md`. Rare timing windows; none seen live.
- **F4 (display, low).** The System health "Open ports" card reads sockets, not the firewall, so firewalled ports still show as open.
- **F5 (chat, low, found live 2026-12-16).** The chat's name check treats a capitalised sentence start (e.g. "Your") as an invented name and rejects a correct reply, so the founder gets the fallback summary.
- **F6 (cost, decision).** The Engineering Director's route lists the paid `anthropic_api` first, so each approved step for that role costs about 1 cent.
- Other accepted lows (S05 to S15) are listed with reasons in `docs/state/plans/post-implementation-checks.md`.

## Quality and reliability
- Full pytest on the S15 merge: **1114 passed**. Full Playwright: **51 passed, 1 skipped** (the known phone-only skip).
- Crash, reboot and restore demonstrations: kill -9 at four points (S04); host reboot (S04); restore and rollback rehearsal on live backups (S13, and before both deploys).
- Security: secrets audit over git history, logs and database text columns found no real secret (S13).
- Not run: an outside-in port scan; a recorded iPhone check; a performance run under a full day's load.

## Model and quota efficiency
Build models per slice are in each slice record (sonnet for T1, opus for T2 and repairs; S08 used one fable escalation). Wall times and subscription pauses are only partly recorded: NOT COLLECTED.
Runtime usage per provider and role: the live history was wiped on 2026-12-16 at the founder's request; the earlier ledger is in backup `20261216T021919Z`. From now on: `select provider, model, role, outcome, count(*), sum(input_tokens), sum(output_tokens), sum(cost_usd) from model_usage group by 1,2,3,4;`
Pricing basis (`config/model_policy.yaml`): `claude_cli` and `codex_cli` are subscription (cost zero); `anthropic_api` at policy prices (sonnet 2.0/10.0 per million tokens in/out); free tiers cost zero.

## Deployment and operations
- Host: a Lenovo box with 4 CPUs, about 7 GB RAM, 100 GB disk.
- Services: `aiorg-worker.service`, `build-runner.service` (idle, queue empty), `aiorg-keycheck.service`, `aiorg-guard.service` (firewall), Docker Compose `api` and `postgres`.
- Access: http://100.66.205.39:8000 over Tailscale; from a laptop without Tailscale, an SSH tunnel as the founder's own user (`docs/RUNBOOK.md`, top). Inbound: SSH and Tailscale only.
- Backups: nightly 03:30 UTC to `/srv/aiorg/backups`, kept 14 days, weekly restore test; same disk as the data until an off-machine destination is named (G7 residual).
- Rollback: rehearsed on a copy of the latest backup before each deploy; image `ai-org-api:pre-deploy` kept for the last one.
- The Claude CLI sign-in expires between 2026-12-18 and 2026-12-21: run `claude auth login` before then.

## Decisions and exceptions
- Founder overrides and acceptances: S00 merged with review FAIL; post-implementation checks deferral; D-044 (founder approves every plan); D-046, D-047 (review caps); D-048 (Codex retired from review); D-050 (sandbox reads the CLI sign-in; **not yet knowingly confirmed**); D-051; D-052; D-053 (S15 scope; the plan-risk floor is not narrowed).
- Founder gates: answered in `docs/state/FOUNDER_GATES.md` (G8 firewall applied 2026-12-15).
- Postponed: founder notifications, timezone setting (briefings use UTC).

## Final verdict
**PARTIAL.** Every mandatory slice is built, merged, deployed and exercised live. It is not COMPLETE because: seven early slices (S00 to S05b, S07) closed with a failed or partial independent review and were not re-reviewed; acceptance items 8, 9 and 12 are only partly provable; and two checks need the founder's hands (a recorded phone check and an outside-in scan).

Next actions, in order:
1. Founder runs `claude auth login` before 2026-12-18.
2. Founder decides F1, F6 and D-050; accepts or schedules F3 and F5.
3. Founder opens the dashboard on the iPhone over Tailscale and runs an outside-in port scan.
4. Founder names an off-machine backup destination and sets up notifications.
