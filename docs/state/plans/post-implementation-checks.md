# Post-implementation checks (founder decision 2026-11-26)
Founder: "Mark this as post implementation check and continue unless it affects functionality."
Items an independent review left open, deferred so the build can continue. None breaks normal operation
(each needs a rare timing window or a DB/process failure). Re-check each before FINAL_REPORT (S14); fix, or
keep as accepted risk with the founder's OK. If one is seen in real operation, it stops being deferred.

## From S04 escalation verification (Codex gpt-6.2-sol, static; slice record S04.md)
Priority order: the first three matter most for unattended running.
1. H1: an outcome can commit after the stop fence (plain read of `stopped` before completion/requeue);
   echo.py:298. Effect: in a sub-second window a task finishes or requeues after Emergency stop.
2. H2: stale-watcher restart can stall behind kill_cancelled + spawn mutex with a hung spawn;
   supervisor.py:225. Effect: after a DB failure plus a hung CLI spawn, no self-restart.
3. M8: timeout then quota block returns Queued and requeues a maybe-sent call; a data-class refusal on
   another route can mask maybe_sent; router.py:195. Effect: possible duplicate (paid) call.
4. New: failed halt consumes a stop generation (apply records it before halting); supervisor.py:302.
5. M5: stuck-job cleanup can race normal Procrastinate finalization; supervisor.py:205.
6. M7: existing far-future blocked_until survives the clamp (ledger.py:255); huge Retry-After can
   overflow (providers/live.py:144).
7. Codex-1: shutdown between admission check and claim commit (echo.py:77); task is handed back unsent.
8. New: per-task cancel during the CLI env precheck can still launch the CLI (providers/live.py:66).
9. Tests: router reservation test timing-dependent (test_gateway_router.py:271); waiting-note UI
   rendering, disabled-route logging, `--once` CLI kill untested (test_worker_repair.py:449);
   worker.spec.ts:60 either-or assertion; tasks.spec.ts:42 flaky in parallel runs (another spec's emergency
   stop halts its run; passed on rerun, artifacts/review/S04-e2e*.txt).

## Earlier accepted residuals (unchanged)
SIGTERM path still takes the process mutex (bounded by systemd stop timeout). Founder design note:
the key-holding service runs working-tree code (S00, needs founder acceptance).

## S05 residuals (Codex-accepted; re-check before S14)
- DST fall-back repeated hour: one false "Notion down" alert possible per year (notify.py quiet_between).
- ntfy has no idempotency key: a crash between send and commit can repeat one push (delivery.py).
- An event committed late with an earlier created_at can fall outside both briefing windows (briefing.py).
- model_usage.data_class stores `public`, not the call's effective class (ledger; check uses provider today).
- Constitution (founder_private) makes free-tier routes unreachable for every call: revisit before backlog P1.

## S07 residuals (D-043 low severity; Codex round 5, see slices/S07.md)
- chat.py `_invented_names`: "One task is complete." passes against an unrelated record (plain openers exempt even as subjects). Fix: drop number words from `_PLAIN_OPENERS` or exempt only when no task/job/project noun follows.
- chat.py `_NUMBER`: ".5" read as "5". Fix: allow an optional leading "." in the token.
- chat.py `verify()`: `[:3000]` can cut a verified number. Fix: cap per-claim length before verifying.
- chat.py `_create`: identical messages queued together give one task, both replies name it. Fix: dedupe on the founder message id, not the text.
- Apply migration 0006 and rebuild the dashboard/worker before relying on chat live.

## S08 accepted lows (D-043, 2026-12-15)
- Flush-time storable cleaning (app/db/models.py) covers ORM rows only; Core insert()/update() bypass it (constants only today).
- Field-name redaction over-redacts harmless names containing a credential fragment (e.g. prompt_tokens_details); name gaps are defense-in-depth only now that model-chosen keys are never stored.
- Approve dialog counts cancelled children (ApprovalsPage.tsx:67); chat "approve" misses pending plan approvals (chat.py:241).
- Invalid CEO/Board replies keep no debugging excerpt (only the error).
- Earlier S08 lows: pulse e2e can pass in a gap; invalid plan request has no alert/Failed entry; Retry on a failed Board review answers 409; broad LookupError/ValueError catch in approvals API; some failures only logged; audit actor `founder`, not email; parked board_review not treated as dead; CEO planning capped 12/day; word list can under-label risk; old rows keep their data class; `assignment` redaction pattern eats a closing quote.
- Pre-existing: echo.py `_class` marks secret only on exact "secret" (not fail-closed for unknown classes) -> S13.

## S09 accepted lows (D-043, 2026-12-15; Claude reviewer r1 + r2)
- The founder's engineering task reads `completed` once its card is dispatched, even when its code task ends `failed_qa` (pipeline.py `_dispatch`).
- A code task stays in `awaiting_info` if its Director answer task fails or is cancelled (pipeline.py `_complete_answer` only runs on success); the founder must cancel it.
- Per-task clones under the workspaces directory are never removed (workspace.py `ensure_clone`): disk grows with each coding task.
- The coder CLI's HOME and `~/.claude` tmp-overlay are not size-capped (host temp space/RAM); /tmp is 256 MB (D-050).
- tests/unit/test_sandbox.py `test_output_is_capped_as_it_is_read`: the peak-RSS delta can pass vacuously after a memory-heavy earlier test (the exact-bytes check still guards the class).
- D-050 residuals (decision, not defects): the coder reads the CLI sign-in and reaches LAN/Tailscale/host addresses; egress filter is an S13 task (needs root).

## S10 accepted lows (D-043, 2026-12-15; Claude reviewer r1 + r2)
- No "Correct this" button for agent-to-agent messages: the backend takes target kind `message` but no page lists role messages (the Org page shows them only as edges). Add one when a Messages view exists.
- The weekly review runs inside `briefing_tick` (supervisor.py): it is skipped when `AIORG_BRIEFING_ENABLED` is off or when `briefing.tick` raises in that tick (it catches up the same local day).
- A model-drafted `general`/`briefing` rule applies at once (ARCH §Governance, D-051) and can echo untrusted record text past the injection filter; bounded by the schema, shown with its diff, revertible in one click. The applied-correction alert is `info`, not action-needed.
- Corrections and the weekly review need `AIORG_CEO_LIVE_REPLY=true` on the worker (founder-private text goes to a model); without it a correction ends `failed` with Retry and the review has numbers only. Check the live worker env at deploy.
- Constitution lines have no one-click revert (the Settings page edit restores an older version by hand).

## S13 status and accepted lows (D-043, 2026-12-15; Claude reviewer r1 FAIL -> r2 PASS_WITH_NOTES)
- S04 M8 (item 3 above): FIXED in S13 (echo.finish fails a maybe-sent call after a quota block; router refusal no longer masks maybe_sent).
- Log rotation (health.py `_rotate_one`): older copies are shifted after the log is truncated; if that unlink/rename fails, the
  chunk sits only in `x.log.1.gz.tmp` and the next rotation overwrites it. Rare (writable dir); the failure is alerted.
- Backups share the data disk (G7) until the founder names an off-machine destination. Firewall/egress rules: APPLIED by the
  founder 2026-12-15 (G8, `--apply --inbound`, no `--lan-ports`; self-test PASS; aiorg-guard.service active + enabled).
- LOW (found in the G8 check): the System health page's "Open ports" card reads sockets from /proc/net/tcp*, which can't see the
  firewall. After G8 it still lists 139/445/5580/8090/9090 (wildcard binds) as "All networks" with "needs the founder's firewall
  step", although `inet aiorg_guard` drops them. Fix: the snapshot reads `/etc/aiorg/guard.nft` (or the unit state) and marks ports
  not allowed inbound as "Blocked by firewall". Display only; no alert depends on it.
- Watch in S14: the egress guard rejects new connections by uid aiorg to the host's own LAN/Tailscale addresses, RFC1918 and all
  IPv6 (except loopback). Tests and the e2e stack use 127.0.0.1; anything that dials 100.66.205.39 or a 172.x bridge address as
  aiorg will now fail fast with "connection refused".
- The engineering pipeline still requeues on `Queued` even after a maybe-sent attempt (pipeline.py `_gateway_outcome`, by design:
  local work, but the call itself may repeat on a subscription CLI).

## S15 accepted lows (D-043, 2026-12-16; Claude reviewer r1 FAIL -> r2 PASS_WITH_NOTES -> r3 PASS)
- Chat: a claim citing only `stats:*` keeps the model's words when no number/stamp/quote/name is unvouched; its meaning is not
  checked (e.g. "the last backup failed" citing "No backup has been recorded yet." passes). A failing one is replaced by the stats
  line (three existing grounding tests pin that) instead of going to the fallback.
- Worker: with the reply gateway on, a secret non-CEO `work` task or a role with a card but no model route (e.g. a new department
  role) ends `failed_execution` (nothing sent). Add the route to config/model_policy.yaml when a department's build slice lands.
- Cost: every approved non-CEO plan step now makes one model call (up to 800 output tokens) when `AIORG_CEO_LIVE_REPLY=true`;
  engineering-director's route lists paid anthropic_api (Sonnet) first. Watch the API fuel gauge after the deploy.

## S16 accepted lows and pre-existing (D-043, 2026-12-16; Claude reviewer r1 FAIL -> r2 PASS_WITH_NOTES)
- Sign-in card: a gateway `auth_failed` row keeps the CLI's card FAILED after a re-login until a gateway call to it succeeds, even if
  the status probe says OK (deliberate: a CLI whose status says "logged in" but whose calls are refused would otherwise flap and re-alert).
- Gateway: non-JSON output with sign-in wording on a failed call is now `auth_failed`, not `malformed_output` (the router no longer sets
  `malformed` on `AllRoutesFailed` for it). Intended.
- Gateway: codex stdout that is not JSON is not checked for sign-in wording (stderr and `error`/`turn.failed` events only).
- Ops: if the sign-in watch crashes on the first tick after a worker restart, the card shows the last stored state (may be old).
- Expiry: `codex login status` prints no expiry and `claude auth status` was not run in the build session, so "days left" shows only
  when a CLI reports a date (JSON `expiresAt` family or `expires on <date>` text); otherwise the card says "Expiry date not reported by
  the CLI." Check `claude auth status` once as the founder after the deploy; if it prints no date, the 72 h warning comes only from a
  gateway auth failure. (Reading a credentials file for the date is out of scope: no secret file reads.)
- PRE-EXISTING: `_LIMIT_TEXT` rate-limit detection in `app/gateway/providers/live.py` (claude `result` when not `is_error`, codex whole
  stdout) reads model/tool text in a failed call, so text like "usage limit" in a reply can mark a provider rate-limited. Same class as
  the S16 sign-in fix: use only CLI-authored text.

## S18 accepted lows (D-043, 2026-12-16; Claude reviewer r1 FAIL -> r2 PASS_WITH_NOTES)
- CLI stream fixtures (`tests/fixtures/cli/*.jsonl`) are written to the documented shape of Claude `stream-json` and Codex `--json`,
  not recorded from a live CLI (no live calls in the slice). The answer path (`type == "result"`) does not depend on the tool-event
  shapes, so a mismatch only hides steps. **Check once after the deploy:** run one coder task, then look at Activity for `run.step`
  lines; if there are none, record a real stream (`claude -p --output-format stream-json --verbose`) and fix `StepTracker`.
- "Waiting: sandbox" is only set for a ready task whose reason mentions the sandbox. Today an unavailable sandbox fails the task
  (`_Fail`), so no production path shows that reason yet. Show it (or route that failure to a wait) in S20/S21.
- Command targets are redacted by `redact.py` plus `_ARG_SECRET` (secret-named flags, `-pSECRET`); a secret passed in another form
  (a bare positional argument, an env assignment with an unusual name) can still be shown on the founder-only Activity page. The
  coder sandbox holds no secrets, which bounds this.
- Org cards show the first sub-step plus a count (fixed card height); the full nested list is on the phone list and the role drawer
  does not show it yet.
- PRE-EXISTING (found by S18's Playwright run, not changed): `web/src/features/alerts/AlertBell.tsx` labels the bell "Alerts, N unread"
  but shows "99+" above 99, so axe `label-content-name-mismatch` (serious) fails every page once the e2e database holds 100 or
  more unread alerts. Use the same text in the label (`Alerts, 99+ unread`). The e2e database was cleaned (alerts marked read).
- Flake: `s05b` desktop light hit its 30 s test limit once on a cold start (21 s normally; passes alone and in the rerun).

## S17 accepted lows (D-043, 2026-12-16; Claude reviewer r1 FAIL -> r2 FAIL -> r3 PASS_WITH_NOTES)
- Hard-floor over-match: the broad word pairs put some ordinary UI plans on the floor ("Clear the search box ...", "Remove the
  unused data field ...", "Post the form data to the API", "Add an email field to the contact form", "Open the settings page on
  the server-rendered route", "Add a cost column ..."), so in headless such plans wait for the founder. Safe direction; costs clicks.
  Tune after watching real plans (keep the CEO declaration as the primary signal; the word lists are a backstop).
- `=quota` is a whole word: "quotaexceeded" (one run-together word) is no longer caught by the word list; the CEO declaration still is.
- A founder-edited prompt is stored and sent with data_class `public`; routing is decided by the most sensitive part of each call
  (founder_private task text, pinned CEO/Board routes), so no leak today. Relabel if prompts may ever hold private text.
- A prompt saved without the `hard_floor` instruction makes the CEO omit the field: every plan then waits (fail closed; clicks).
- PRE-EXISTING flake: `tests/unit/test_sandbox.py::test_coder_network_cannot_reach_host_loopback` fails under `-n 4` with
  SandboxUnavailable (slirp4netns not ready); passes alone (15/15). Seen again in the S17 full run.

## S19 accepted lows (D-043, 2026-12-16; Claude reviewer r1 PASS_WITH_NOTES -> r2 PASS_WITH_NOTES)
- `app/org/deliberation.py` finalise: `except GatewayError: break` also catches `Halted`/`Queued`. A build pause (or quota)
  between the CoS critique and the CEO finalise stamps the draft with every point "unanswered" instead of requeueing. The plan
  is still valid and gated by the autonomy level; stop/cancel is handled later by the worker. Fix: requeue on Queued/Halted.
- Settings > route override offers `anthropic_api:claude-sonnet-5-5` for `ceo.plan`, but the overflow-only rule (D-055) always
  moves the paid entry last, so choosing it has no visible effect. `overflow_only` lives in `config/model_policy.yaml` while the
  ALLOWED set is hard-coded in `planning.py`. Fix: hide paid entries from overflow-only route options or label them "overflow".

## S20 accepted lows (D-043, 2026-12-16; Claude reviewer r1 FAIL -> r2 PASS_WITH_NOTES)
- `app/engineering/pipeline.py` `MAX_TEST_DEFECTS=10`: only the first 10 failing test names (alphabetical) are fingerprinted, so
  a repeat of the 12th failing test is not caught as a repeat; the S17 round budget still ends the loop.
- After a founder Retry, a crash before the first review or question drops the coder session (that round starts cold). Costs
  tokens only, never wrong data.
- F1: the CEO can only assign the Engineering Director, so every approved plan step becomes a coding task, also non-code steps
  (those will likely fail QA with "nothing was committed"). Fix when the CEO can assign other roles.
- S20 deviations from the acceptance text (declared, reviewer agreed): QA has no test-running tool (forged-result risk; it gets
  the sandboxed test output), the lint step is `py_compile`, the 30% fewer-calls target is not met on S14 (7 -> 7).
- The coder session dir (like the clone, pre-existing) stays on disk after a cancel or failed_execution with no Retry.
- Pre-existing e2e fragility: the e2e Postgres volume survives `e2e-stack.sh up`, so each run adds decided plans. At 29
  Decided cards the last `axe` scan in `s08.spec.ts` overran the 30 s test limit (4/4 failed; 6/6 passed after
  `e2e-stack.sh down` + `up`). The Approvals "Decided" list is also unbounded (no pagination). Fix: paginate Decided, or have
  `up` clear old plans the way it marks alerts read.

## S21 accepted lows (D-043, 2026-12-16; Claude reviewer r1 FAIL -> r2 PASS_WITH_NOTES)
- With auto-deploy off, a commit to the live tree's main after an org merge makes `workspace.ensure_bare` raise "diverged" for
  new ai-org tasks until someone merges `org/main` into main by hand or deploys it. No data loss (the merge is on `org/main`
  in the live tree; the error says what to do). Fix idea: an alert on the first divergence.
- `repos.remote_kind` accepts a percent-encoded password in an ssh:// URL (`ssh://git%3Apw@host/x`). ssh never uses a URL
  password; storage hygiene only. Fix: refuse `%` in the user part.
- D-055 (outside repos are PR-only) is enforced at API save; `results.deliver` would still merge an outside repo whose stored
  `merge_mode` is local-merge (only via a direct DB write; the API is the only app path). Fix: a DB CHECK or a deliver guard.
- A PR/merge step lost to a worker crash leaves `result_pending` on the run (visible, not retried automatically).
- Deploy: the old worker stays up (idle, no dispatch) while the live tree moves and the API migrates, until the final restart;
  a rollback restores the pre-deploy set, so founder edits made during the deploy are lost (RUNBOOK §5); a deploy killed by a
  worker restart is recorded failed/critical and needs RUNBOOK §5 by hand.
- Package-index egress (install step) is a possible data channel, but the install sandbox sees only the task's checkout and
  cache; the coder sandbox already has unfiltered internet (D-050 residual).

## S22 accepted lows (D-043, 2026-12-16; Claude reviewer r1 PASS_WITH_NOTES)
- The 40% repair-prompt target is missed on whole prompts (1% red tests, 16% QA rejected): the Constitution is ~80% and goes
  in every call (D-023). Prompt caching lowers its price on `anthropic_api` only.
- Estimator "tuning" is a display-only real/estimated factor on Usage > Context (`app/api/usage.py`); `len//3` still drives
  the prompt cap (deliberate: tuning it down would loosen a gate).
- `app/engineering/lessons.py`: no unique constraint on (repo, fingerprint); two reviews failing at once can add duplicate
  lesson rows in Approvals (prompts are unaffected, `active()` dedups). Fix: unique index.
- `app/engineering/lessons.py`: the fallback defect "the reviewer rejected the change" (pipeline.py) can become a useless
  lesson after 3 reviews, auto-added in headless mode. Fix: skip the fallback fingerprint.
- `app/engineering/context_pack.py`: default-branch file names (charset-limited) reach the system prompt unwrapped, for the
  coder and QA. Only merged content is mapped, the same trust as the repo's CLAUDE.md.

## S23 accepted lows (D-043, 2026-12-16; Claude reviewer r1 PASS_WITH_NOTES -> r2 PASS)
- `app/workers/supervisor.py` `health()`: a thread's held time is monotonic and compared with the wall-clock `finished_at`; a large
  NTP step could miss or cause one worker restart. Never wrong data.
- The ops tick runs one step after another: during the nightly backup/restore test the watchdog waits (it catches up after).
- PRE-EXISTING: with two coders at once, freeing the QA card (`control.set_idle_if_free(db, QA, ...)`, pipeline and watchdog)
  counts only tasks assigned to QA, so it can show idle while another task's review still runs. Display only.
- Flake seen once: `tests/integration/test_s22_context.py::test_outside_headless_a_lesson_waits_for_the_founder` under `-n 4`
  (no lesson row); passed alone and in a rerun of the same set. Cause not established; print the three reviews' reviewer and
  verdict if it recurs.

## S12 note
- S12: `skills.load_skill` (the approved-and-pinned gate) has no runtime caller yet; wire it where the first runtime skill load is added (Skills Librarian, backlog). A department's policy record is `enacted: false` until its build slice adds the comm_matrix and model-policy rows. A department name (slug) cannot be reused after a rejection.

## S24 accepted residual risks (D-043, all LOW)
- Org chart "done" spark: resolved via `/api/tasks` (newest 200); a run finishing on an older task shows no spark.
- `e2e/s24.spec.ts` leaves a few purpose-tagged events (`s24_e2e`) in the e2e DB; events are append-only by trigger.
- Phone: the org list has no dots or conversation bubbles (canvas is desktop only); the live feed shows the same events.

## S25 (2026-12-17)
- PRE-EXISTING (LOW): `/api/activity` returns a secret task's raw `task_title` to the logged-in founder (Activity page since S18). The S25 role panel's Log tab therefore shows it while the panel's other tabs show SECRET_TITLE. Consider applying `shown_title` in activity.py.
- Peer-pair chat bubbles (no reporting line) can sit over the edge of a card (placement from S24).

