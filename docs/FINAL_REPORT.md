# Final Engineering Report
Generated in S14 on 2026-12-15 from `docs/state/slices/*.md`, the test logs in `artifacts/test-logs/`, the review files in `artifacts/review/` and `docs/state/plans/post-implementation-checks.md`. Anything not measured says NOT RUN or NOT COLLECTED. Nothing here comes from memory.

## Executive result
**Overall acceptance: PARTIAL.** The code on `main` passes every automated check named in this report. The live stack does not run it yet, and several acceptance items are verified only with fake providers or emulated devices.

- Deployment status: **PARTIAL.** Live (running now): slices up to S05 (daily briefing, dashboard, durable worker). Merged to `main` but **not deployed**: S07 to S13 (chat, CEO planning and Board review, engineering pipeline, policies and corrections, departments, backups and health page). The live database is at migration 0005; `main` is at 0010. The deploy steps are in `docs/RUNBOOK.md` §4 and need the founder, because the worker must be stopped first.
- Slices done: 13 (S00 to S05, S05b, S07 to S10, S12, S13; S11 was merged into S10). S06 is deferred by decision and is not mandatory. S14 is this report. Of the 13, five passed an independent review in full (S08, S09, S10, S12, S13). S05 passed a Codex review but is marked partial (its find-bugs check was a same-vendor stand-in). The other seven are done with a failed or partial review (S00, S01, S02, S03, S04, S05b, S07), each recorded below.
- Phases done (local git tags, nothing pushed): A, B, C, D. Phase E (hardening, this audit) ends with S14.
- Full suites on the final S14 commit: see "Quality and reliability".
- Largest open issues: (1) nothing from S07 to S13 is live; (2) an approved CEO plan does not start the coding pipeline (finding F1); (3) open items from the S04 review (H1, H2) are unfixed; (4) no real-iPhone or outside-in port-scan check was possible from the build host.

## What the founder can use today
Live now (running stack, up to S05):
- Status briefing: **working.** Daily 06:30 UTC to the Notion Inbox, with evidence links per item and a deterministic QA pass (S05 record; `tests/integration/test_briefing.py`).
- Alerts and the dashboard (org chart, tasks, failed tasks, emergency stop, fuel gauges, Today page): **working** (S02 to S05b records).
- Durable worker with restart safety: **working.** Reboot test on 2026-11-26 passed (S04 record).

Built, tested, merged, **not live until the deploy**:
- Chat with the organization: **partial.** Works with fake providers and in the e2e stack; real replies also need `AIORG_CEO_LIVE_REPLY=true` on the worker.
- CEO plan, Board review and founder approval: **partial.** Fully tested, not live. The plan's steps run as ordinary tasks (F1).
- Engineering pipeline (Director, sandboxed coding worker, QA, repair rounds): **partial.** Tested with a fake coder and a real sandbox; never run with a live coder model. Reached only by a request addressed to the Engineering Director (F1).
- Corrections, policies and the weekly review: **partial.** Tested, not live; need `AIORG_CEO_LIVE_REPLY=true`.
- Add-a-department flow: **working in tests.** A department's roles stay inactive until their own build slice.
- Backups, System health page, runbook, rollback: **working.** Backups and a restore test ran against the live data on 2026-12-15 (see Deployment and operations). The nightly job and the health page start after the deploy.
- Notifications to the phone (ntfy) and Notion mentions: **not delivered.** The founder postponed the setup on 2026-11-30.
- Projects in the backlog (D-038): not in scope, not built.

## Scope and delivery (per slice)
Reviewer names are as recorded in each slice record. "Codex" is `gpt-6.2-sol` (or `gpt-6.3-astra` for S08 r7 to r12), cross-vendor. "Claude reviewer" is Opus 5.5 in a fresh context, same vendor (D-048 dropped Codex on 2026-12-15).

- **S00 Preflight, T1.** Done by founder override with review FAIL x4 (Codex). The runner rewrite was not independently re-reviewed afterwards. Residual: rate-limit wait and Notion posting were untested live at the time.
- **S01 Walking skeleton, T1.** Done, review partial (Codex R3 FAIL, items fixed, not re-reviewed). Tests: pytest 21, Playwright 4. Cookie `Secure` flag is off by founder decision (plain http over Tailscale).
- **S02 Tasks and events, T1.** Done, review partial (Codex R3 FAIL, last fixes not re-reviewed). pytest 43, Playwright 9. Accepted: the live event stream can skip or repeat one event across a reconnect.
- **S03 Model gateway, T2.** Done (merged with S04). Codex R3 FAIL, repair budget exceeded, `/code-review` and `differential-review` not run: review partial. Live calls recorded for five providers.
- **S04 Durable worker, T2.** `[x]` with review verdict **FAIL** and a founder-accepted deferral. pytest 184, Playwright 17, kill -9 at four points, reboot test passed. Open items H1, H2 and others remain in `post-implementation-checks.md`. This is not a passing independent review.
- **S05 Constitution, briefing, alerts, T1.** Done, Codex PASS_WITH_NOTES after 3 repair rounds (the third approved by the founder); the find-bugs stand-in was the same-vendor reviewer. pytest 259, Playwright 19.
- **S05b Dashboard refresh, T1.** Done, review partial: Codex FAIL (7 items, fixed), same-vendor reviewer PASS_WITH_NOTES. vitest 31, Playwright 23.
- **S06.** Deferred (backlog). Not mandatory.
- **S07 Chat, T1.** Done under D-043: Codex round 5 **FAIL** with 4 low defects accepted. The independent review did not pass. pytest 98 targeted.
- **S08 CEO planning, Board, chain of command, T2.** Done: Codex rounds 1 to 13 (all FAIL except round 10, which passed under an older prompt), then Claude reviewer rounds 14 to 18, round 18 PASS_WITH_NOTES. Rounds 16 to 18 exceeded the cap of 3 by supervisor exception. Lessons recorded in S08.md.
- **S09 Engineering pipeline, T2.** Done: Claude reviewer R1 FAIL (1 serious, fixed), R2 PASS_WITH_NOTES. Full pytest 939, Playwright 31 passed. The sandbox is unprivileged bubblewrap (D-050), not a separate user.
- **S10 Policies and corrections (S11 merged in), T1.** Done: Claude reviewer R1 PASS_WITH_NOTES, R2 PASS. Full pytest 974, Playwright 35 passed.
- **S12 Registration flow, T1.** Done: Claude reviewer R1 PASS_WITH_NOTES (7 lows), R2 PASS. Full pytest 1017, Playwright 39 passed.
- **S13 Hardening, backups, T2.** Done: Claude reviewer R1 FAIL (1 serious, fixed), R2 PASS_WITH_NOTES. Full pytest 1070, Playwright 43 passed. Founder applied the firewall script (G8).
- **S14 Final audit, T1.** This report. Independent review: see "Quality and reliability".

## Scenario results (S14)
The scenario test is `tests/integration/test_s14_scenario.py`. It uses fake providers, a real database, the real chain of command, the real sandbox and real git. Each assertion reads the ledger, the audit log or the stored rows.

Full scenario, `test_request_to_briefing_is_traceable_end_to_end`: PASS.
- Founder request, CEO plan, Board agrees, founder approves, the plan step runs and completes.
- Founder request to the Engineering Director, a coding worker writes a defective change, QA rejects it (its own test fails), the repair round passes, and the task completes with a `qa_reviews` row as its check record.
- The briefing is built by the Chief of Staff. Every item resolves to an existing row, and every completed task above appears as a "Completed" item through its event.
- The chain briefing item, event, task, message, run, gateway call (`model_usage`), QA review and diff is navigable. The count of `ok` ledger rows equals the number of calls the fake providers received. Only `claude_cli` and `codex_cli` appear in the ledger.

Negative tests, all PASS:
- Approval denied: plan rejected with a reason, both steps cancelled, nothing claimable, no worker call, a second approve answers 409.
- Quota exhausted: the provider is marked blocked until its reset, the task goes back to `ready`, no plan is invented, and the blocked provider is called once.
- Provider outage: the plan task ends in a visible failed state with a reason; the call is not resent. A Board outage hands the decision to the founder, who cannot approve an unreviewed plan.
- Chain-of-command violation: four disallowed sender/recipient pairs are refused and the refusal is audited; no message row is stored.
- No self-certification: a code task in `verifying` cannot be completed without a check record, with a forged QA record naming no real review, or with a deterministic record (only a passing QA row of that task opens the gate).
- Worker crash: covered by `tests/integration/test_worker_crash.py` (real `kill -9` at four points, no resend) and `test_worker_repair.py`; these run in the full suite below.

## Acceptance criteria (VALIDATION.md, 13 items)
Verdicts are for `main` with fake providers unless stated. "Live" means the running stack.
1. Permissions: **VERIFIED.** `test_planning.py`, `test_engineering.py` (only the coding worker gets tools and a workspace), S14 chain test. Denials are audited.
2. Chain of command: **VERIFIED.** Disallowed messages rejected; escalations need evidence that exists and involves the sender; rate-limited.
3. Isolation: **VERIFIED WITH EXCEPTIONS.** `tests/unit/test_sandbox.py` (secrets directory, sibling clones, build repo and Docker socket are unreachable; tests run without network). Exceptions: the coder can read its CLI sign-in (D-050, founder to confirm), and its network reach to the LAN, Tailscale and host addresses is closed only by the host firewall the founder applied (G8, self-test PASS). That firewall was **not** checked from outside.
4. Durability: **VERIFIED for tasks.** Restart and `kill -9` tests; live reboot test (2026-11-26) covered tasks, not a queued task. Messages, approvals and policies survive restarts in tests only, because they are not live.
5. Idempotency: **VERIFIED WITH EXCEPTIONS.** Effects ledger; a possibly-sent model call is never resent (S04 M8 fixed in S13). Open: ntfy has no idempotency key, so a crash between send and commit can repeat one push. The pipeline requeues a local coding task after a possibly-sent attempt, by design.
6. Traceability: **VERIFIED through the API and database** (S14 scenario). The browser path from a briefing item to a diff is covered piecewise by the S05 and S09 Playwright specs, not in one run.
7. No self-certification: **VERIFIED for code tasks.** Only kind `code` is gated on a passing QA row. Other kinds (plan steps, chat tasks, briefings) complete on a deterministic check record, not a QA review.
8. Quota and budget: **PARTIAL.** An exhausted envelope stops that provider's use and queues the call (`test_exhausted_envelope_falls_back_then_queues_then_recovers`). Paid use is not gated by a per-use approval: `anthropic_api` is enabled in policy behind a $30/month hard cap and a $1/day soft limit, and by whether its key is set. Whether the key is set was not checked (the status file is outside this session's reach).
9. Data routing: **VERIFIED by routing tests and by provider.** `founder_private` to a free tier is refused and never called (`test_gateway_router.py`). A ledger audit by data class is **not possible**: `model_usage.data_class` stores `public`, not the call's effective class (S05 residual). The S14 test audits by provider instead.
10. Founder authority: **VERIFIED in tests.** Corrections create policy versions that later prompts cite; governance guards are unit-tested. Not live.
11. Failure safety: **VERIFIED.** Timeout, outage, crash and QA rejection end in visible states (S14 negatives, `test_worker_crash.py`, `test_engineering.py`).
12. Usability: **PARTIAL.** Playwright at 1440x900 and 390x844, light and dark, axe with zero serious or critical issues, no console errors. These are emulated viewports, not an iPhone. Login and session protections are tested; the cookie has no `Secure` flag by founder decision (http over Tailscale).
13. Backups: **VERIFIED.** A backup of the live database restored into a throwaway container on 2026-12-15: 24 tables and 904 rows match, 6 artifact files verified (restore test, `docs/state/slices/S13.md`); the 904 rows also match after the rehearsal's restore and rollback (`artifacts/test-logs/s13-rollback-demo.txt`).

## Findings from this audit
- **F1 (design gap, medium).** The CEO's plan steps are created as plain `work` tasks, so approving a plan never starts the Director, coding worker and QA chain; only a founder request addressed to the Engineering Director does (`FOUNDER_KINDS`, S09 design). The S14 scenario therefore runs the two halves in one organization. Joining them means a plan step assigned to the Director would start the pipeline from model-written text. That is a trust-boundary decision for the founder, not a fix to slip into an audit slice.
- **F2 (acceptance not provable, low).** The ledger stores the wrong `data_class`, so criterion 9 cannot be audited from the ledger column alone.
- **F3 (pre-existing, from the S04 review, still open).** H1: an outcome can commit after the stop fence (sub-second window after an emergency stop). H2: a stale-watcher restart can stall behind a hung spawn after a database failure. Items 4 to 9 in `post-implementation-checks.md`. Each needs a rare timing window. None has been seen in live operation. They need the founder's OK as accepted risks or a fix slice.
- **F4 (display, low).** The System health "Open ports" card reads sockets, not the firewall, so it still lists firewalled ports as open to all networks.
- All other accepted lows (S05, S07, S08, S09, S10, S12, S13) are listed with reasons in `docs/state/plans/post-implementation-checks.md`.

## What worked / what did not
Measured, from the slice records:
- Cross-vendor review found real defects early (S01 session revival, S02 stale transitions, S04 send after stop). It also failed S08 thirteen times and S07 five times, mostly on classes of secret handling. The S08 rounds 14 to 17 chased spellings of credential field names; the fix that ended it removed the path (model-chosen keys are never stored).
- A test that ran `git checkout` in the build repo explained the "unexplained checkouts" in S02 and S03 (S04 record). Fixed with a guard fixture.
- After repairs moved to `opus` by class (S08 r11 onward) and review moved to the Claude reviewer (D-048), S09, S10, S12 and S13 each passed in two rounds. The records do not show whether that change caused it: the later slices were also smaller in scope.
- Hypotheses, not measured: that the live coder model will behave like the fake coder under QA. No live coding run has happened.

## Quality and reliability
- Full pytest on the S14 code (commit d9401e2; later commits change only docs): **1081 passed**, exit 0, 8m11s (`artifacts/test-logs/s14-full-pytest.txt`).
- Full Playwright on the same code (`scripts/e2e-stack.sh up` and `test`): **47 passed, 1 skipped** (the known phone-only skip), exit 0, 8.6 min (`artifacts/test-logs/s14-full-e2e.txt`). It includes the new Final report spec at desktop and phone, light and dark, with axe and console checks.
- S14 scenario file alone: 11 passed (`artifacts/test-logs/s14-scenario-4.txt`).
- Crash, reboot and restore demonstrations: kill -9 at four points (S04); host reboot (S04, 2026-11-26); restore of a live backup and rollback to the previous release (S13, 2026-12-15).
- Security: secrets audit over git history, logs and every database text column found no real secret (4 hits, all examples or fakes; `artifacts/test-logs/s13-secrets-audit.txt`). Sandbox and chain-of-command tests are in the suites above.
- Not run: an outside-in port scan from the LAN; any run on an iPhone; any live-provider coding task; a performance run under a normal day's load beyond the S13 sample (RAM 3.2 GB free under the full suite; decision: keep 2 concurrent agents).
- Needs manual verification by the founder after the deploy: the dashboard over Tailscale on the phone; one real chat reply; one real plan with the Board's review.

## Model and quota efficiency
Build, per slice (from the records): S00 to S03 sonnet main session with Codex review; S04 sonnet implementation with an opus plan; S05 opus session; S05b opus; S07 sonnet; S08 sonnet and opus with one fable plan revision and one fable escalation; S09 opus (5 sessions); S10 sonnet; S12 sonnet; S13 opus; S14 sonnet. Continuations, wall times and pauses are only partly recorded: S00 about 40 min, S01 about 1.5 h, S09 and S10 one day each. Subscription-window pauses are not recorded in the records. This is NOT COLLECTED.

Runtime, per provider and role (calls, tokens, cost): **NOT COLLECTED.** The session could not run a read-only query against the live database, and the live database does not hold the S07 to S13 traffic anyway (those features are not live). Pricing basis in policy: `claude_cli` and `codex_cli` are subscription (cost recorded as zero, tokens often UNKNOWN), `anthropic_api` is API at the prices in `config/model_policy.yaml` (haiku 0.10/0.50, sonnet 2.0/10.0, opus 4.0/20.0 per million tokens in/out; source: the file, not re-checked against the vendor's page), free tiers cost zero. The founder can produce the numbers with this one query on the live database:
- `select provider, model, role, outcome, count(*), sum(input_tokens), sum(output_tokens), sum(cost_usd) from model_usage group by 1,2,3,4;`

Live provider calls recorded in S03 (ledger rows with outcome ok): claude_cli haiku, codex_cli, anthropic_api haiku, openrouter_free, gemini_api flash-lite. One Gemini route returned 503 and one OpenRouter call returned an empty reply (handled as malformed). No cost per verified task is computable from the records.

## Deployment and operations
- Host: a Lenovo box with 4 CPUs and about 7 GB RAM (3.7 GB available at idle with a build session running), 100 GB disk.
- Services: `aiorg-worker.service` (host worker), `build-runner.service`, `aiorg-keycheck.service`, `aiorg-guard.service` (firewall, active and enabled since G8), Docker Compose stack `api` and `postgres` (both up two weeks and healthy when checked for this report). Python 3.12, PostgreSQL 17, Node 22 build image.
- Access: dashboard at the Tailscale address on port 8000 (http), from a laptop through `ssh -N -L 18000:<tailscale-ip>:8000`. No public Funnel. Inbound: SSH and Tailscale only (founder-applied firewall, self-test PASS; not scanned from outside).
- Backups: nightly 03:30 UTC to `/srv/aiorg/backups`, kept 14 days, weekly restore test. The backups are on the same disk as the data until the founder names an off-machine destination (G7 residual).
- Rollback: demonstrated on 2026-12-15 against live data: upgrade 0005 to 0010 (healthy in 11.1 s), roll back to 0005 (healthy in 8.6 s, 904 of 904 rows).
- Monitoring: System health page, ops alerts, log rotation, weekly backup line in the briefing. All start with the deploy.
- Runbook: `docs/RUNBOOK.md`.
- The Claude CLI sign-in expires between 2026-12-18 and 2026-12-21: run `claude auth login` before then.

## Decisions and exceptions
- Founder overrides and acceptances: S00 merged with review FAIL (2026-11-24); post-implementation checks deferral (2026-11-26); D-044 (the founder approves every plan after the Board); D-046 and D-047 (review caps); D-048 (Codex retired from review); D-050 (coder sandbox is unprivileged bubblewrap, reads the CLI sign-in; **the founder has not yet knowingly confirmed this**); D-051 (model-drafted general and briefing rules apply at once, revertible); D-052 (departments).
- Founder gates: answers are recorded in `docs/state/FOUNDER_GATES.md` (not re-read for this report). From the slice records: G6a answered NO (approvals stay in the dashboard), G7 backups to `/srv/aiorg/backups` for 14 days, G8 firewall applied.
- Postponed: founder notifications (Notion user id and ntfy topic), timezone setting (briefings use UTC).
- Deferred features: S06 and the backlog projects; the "easy create or delete specialists" and "React dashboard creator" priorities have no slice.
- Open questions for the founder: the F1 wiring decision; acceptance of F3 and the other accepted lows; D-050 confirmation; an off-machine backup destination; whether to run a real-iPhone check and an outside-in port scan.

## Final verdict
**PARTIAL.** Every mandatory slice is built and merged, and the scenario, negatives and 13 acceptance items pass or are listed above with their limits. It is not COMPLETE because: the S07 to S13 features are not deployed; five of thirteen done slices passed an independent review in full while eight were closed with a failed or partial one (S05 included); acceptance items 8, 9 and 12 are only partly provable; and two checks need the founder's hands (a phone check and an outside-in scan).

Next actions, in order:
1. Founder deploys per `docs/RUNBOOK.md` §4 (stop worker, `docker compose up -d --build`, start worker; back up the database first). Set `AIORG_CEO_LIVE_REPLY=true` knowingly.
2. Founder decides F1 (should an approved plan start the coding pipeline?) and confirms D-050.
3. Founder runs `claude auth login` before 2026-12-18, then one live chat, one live plan and one live coding task; re-run the ledger query above.
4. Founder runs an outside-in port scan and opens the dashboard on an iPhone over Tailscale.
5. A fix slice for F3 (H1, H2) and F2 if the founder does not accept them as risks.
