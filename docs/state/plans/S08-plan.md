# S08 plan (T2): CEO planning, chain of command, Board Advisor, approvals

> **D-044 (founder, 2026-12-15) supersedes every auto-approval statement below.** Both thresholds are `low`: every
> CEO plan gets a Board review and then waits for the founder, whatever its risk or the Board's verdict. The risk
> rating and topic list only label the card now; no approval gate depends on them. There are no threshold settings
> (`needs_board`/`needs_founder` are gone), and a plan whose review produced no verdict can only be rejected.
Produced by feature-dev code-explorer + code-architect (opus). Status: Codex plan review r1 FAIL, r2 FAIL (revisions 1-2 below); r3 FAIL, r4 FAIL (Revision 4), r5 FAIL (Revision 5), r6 FAIL (Revision 6, fable), r7 pending.

## Decisions
- Reuse the worker's crash-safe model-call path (`echo.finish`, `core/effects` MODEL_ACK) for CEO plan and Board review
  calls, keyed by `tasks.kind`. No new gateway routes: default `ceo` route is codex, `board-advisor` is opus.
- comm_matrix lives in `config/governance.yaml` (hash recorded in each audit), not a DB policy table (DB-versioned policy
  belongs to the corrections slice). One choke point `chain.send()` for every role-sent message.
- Backend enforces risk (keyword/major/size floor over the CEO's own classification) and approval gating; prompts do not.

## Migration 0007 (bump `SCHEMA_HEAD` in app/workers/host.py:34)
- `tasks`: `kind` (work|plan_request|board_review, default work), `plan_id` FK plans nullable indexed.
- `plans`: id, request_task_id UNIQUE FK, review_task_id, status (invalid|in_review|awaiting_founder|approved|rejected),
  error, raw_excerpt (redacted ≤2000), summary, body JSON, ceo_risk, risk, change, risk_reasons, board_verdict
  (agree|prefer_alternative|strong_disagreement|unavailable), board_rationale, board_alternative, created_at, decided_at.
- `task_dependencies`(task_id, depends_on_id) PK pair, CHECK differ.
- `approvals`: id, kind (plan|decision), plan_id, title, summary, risk, status (pending|approved|rejected), reason,
  requested_by, decided_by, decided_at, created_at; partial unique: one pending per plan.
- `messages`: id, sender, recipient, purpose, body (redacted ≤4000), task_id, plan_id, evidence_refs JSON, escalation,
  created_at; index (sender, purpose, created_at).

## Modules
- `config/governance.yaml`: comm_matrix (explicit from/to/purpose, from ARCH §Chain of command) + planning thresholds
  (board_review_min_risk medium, founder_min_risk high, major_needs_founder, escalation_daily_limit 3, keywords, max_tasks 10).
- `app/policy/governance.py`: load/allowed/floor_risk. `app/policy/chain.py`: `send()` + ChainOfCommandError.
- `app/org/planning.py`: PlanOut/TaskCard/BoardOut (pydantic extra=forbid, deps known, no cycles, assignees allowed),
  parse_plan, plan_call, board_call, apply_plan, apply_review, decide.
- `app/core/deps.py`: `claimable()` clause (ready AND deps completed AND (plan_id null OR plan approved)); used at
  echo.py:54 and supervisor.py:198.
- API: `app/api/approvals.py` (GET list, POST decision approve|reject, reject needs reason), `app/api/messages.py` (403/429).

## send() order
allowed(sender,recipient,purpose) -> escalation needs evidence_refs matching `^(task|plan|run|message):[\w-]+$` and an
existing row -> rate limit via `pg_advisory_xact_lock` + count ≤3/24h per sender. Reject = AuditLog + event written in a
separate committed Session before raising (caller rollback cannot erase it). Success = messages row + `message` event
with escalation flag.

## CEO flow
chat._create with role ceo -> kind=plan_request. finish() handler table. Malformed output: exactly one provider call,
Plan(status=invalid, error, redacted excerpt), request task failed_qa, audit, zero children. Valid: risk=max(ceo,floor);
children created with plan_id + deps; risk < board min -> approved, children ready; else children draft + board_review
task, plan in_review. Idempotent via UNIQUE request_task_id.
Gating twice: `tasks.transition` refuses READY when plan_id set and plan not approved; `claimable()` filters the queue.

## Board
Verdict agree | prefer_alternative | strong_disagreement. strong -> decision Approval + raise_alert(action_needed) +
send(board-advisor->founder, disagreement, evidence). Founder approval required when risk≥high, major, strong, or board
unavailable (malformed board output fails closed). Else approved and children draft->ready.

## Approvals
decide() locks row, 409 unless pending. Approve: plan approved, children ready. Reject: plan rejected (terminal),
children cancelled, reason persisted. Old transition/chat-approve paths stay for plain awaiting_approval tasks and are
refused for plan children.

## Frontend
`/approvals` page (Pending/Decided, approve/reject dialog, loading/empty/error, phone, keyboard), nav badge; live-event
pulses carry escalation; org chart draws temporary edges for sideways messages, red flash for escalations (reduced-motion safe);
regenerate API types.

## Tests (adversarial listed)
worker->founder rejected+audited (audit survives rollback), wrong purpose, unknown role, missing/fake evidence, 4th
escalation 429, concurrent sends at count 2; strong disagreement -> decision+alert+children unclaimable; high-risk (incl.
"low" plan with "delete production database") needs founder, bypass attempts via transition/chat approve fail, reject persists
and cannot be re-approved; malformed CEO output matrix (non-JSON, extra key, cycle, unknown dep, worker assignee, 11 tasks,
bad risk) = 1 call, failed_qa, 0 children; crash/replay = one plan. vitest + Playwright for approvals and edges. Full suite.

## Revision 1 (after Codex plan review round 1: FAIL, 7 serious + 2 low)
1. **Major skips founder?** One function `needs_founder(plan)` (risk>=high OR change==major OR board strong/unavailable) and
   `needs_board(plan)` (risk>=medium OR change==major). `floor_risk` raises any major plan to >=medium, so every major plan is
   reviewed, and nothing is auto-approved without `needs_founder()` being evaluated. Test: low-risk major plan -> founder approval.
2. **Message API trust.** `POST /api/messages` never reads a sender from the body: sender is fixed to `founder` (the only
   principal with a session). Agents call `chain.send()` in-process only (agent credentials arrive with S09). Escalation
   behaviour (evidence, rate limit) comes from the matrix entry's `escalation: true`, never from a caller flag; the `escalation`
   column is derived. Evidence must exist AND be sender-linked (task assigned to the sender, or an event/audit row with
   actor==sender on that task/run, or the plan whose review task is assigned to the sender); `message:` refs alone are not
   accepted. Tests: forged flags, unrelated evidence, founder->worker via API = 403 audited. Relevance beyond linkage cannot be
   machine-checked: recorded as a residual risk (low).
3. **Chat bypass.** `chain.authorize(db, sender, recipient, purpose, ...)` is the real choke point (matrix check + evidence/rate
   limit + reject audit + `message` event); `send()` = authorize + `messages` row. `chat.post` and chat replies
   (chat.py:104-128, 680-687) call `authorize` (`purpose="chat"`, founder<->ceo/chief-of-staff) instead of emitting events
   directly. CEO<->Board handoffs use `send()` so org-chart edges come from the same path.
4. **CEO entry points.** In `create_task`: assignee `ceo` created by the founder (chat or `POST /tasks`) => `kind=plan_request`.
   `kind=work` CEO tasks (pre-existing rows, internal ack path) are unchanged. `@CEO` Q&A (`answer()`) creates no task and
   changes no state, so it cannot skip approval (documented). Tests for both entry points.
5. **Review task exemption.** The `board_review` task has `plan_id = NULL` (linked only via `plans.review_task_id`), so neither
   gate blocks it. Integration test dispatches and claims the review while the plan's children stay draft.
6. **Atomicity.** `create_task(..., commit=False, status=, kind=, plan_id=)`; `apply_plan` creates the plan, ALL children (always
   `draft`), dependencies and the board task inside `finish()`'s single transaction; auto-approval promotes draft->ready in that
   same transaction. Nothing runnable exists before commit. `decide()` locks plan + children FOR UPDATE and promotes only children
   still `draft` (a child cancelled meanwhile stays cancelled; count recorded in the audit). Tests: exception injected after the
   first child => full rollback, replay yields exactly one plan; cancel racing a decision.
7. **Stranded decisions.** Dead-letter/failed `board_review` task (echo.py failure path) => plan `awaiting_founder`, verdict
   `unavailable`, pending approval created in the same transaction as the failure (fails closed to the founder).
   Strong disagreement writes approval + alert FIRST; the board->founder `send` runs in a SAVEPOINT (`begin_nested`) with the
   rate-limit error caught, so the cap can never roll back the decision. Reject audit is already a separate committed session.
   Tests: exhausted review retries; strong disagreement as the 4th escalation of the day.
8. **Populated upgrade.** Existing tasks default `kind='work'` (queued CEO tasks keep the ack path, intentionally); `chat_messages`
   stays the founder transcript, `messages` holds role traffic. Test: populate at 0006, upgrade to 0007, verify rows preserved.
9. **Provenance (low).** `plans.policy_hash` and each audit detail record the governance.yaml sha256; diff/author/reason live in
   git history until DB-versioned policy lands with the corrections slice. Accepted residual risk (low) if it stands.

## Revision 2 (after Codex plan review round 2: FAIL, 4 serious + 1 low)
1. **Other emit paths.** `create_task` takes `sender` (default `founder`) and calls `chain.authorize(sender, assignee, purpose)`
   instead of its direct `message` emit. Matrix gets explicit `founder -> <every role>` purpose `assign` (founder authority, written
   out, not a wildcard in code); plan children use sender `ceo`, purpose `work`. Briefing emit (briefing.py:404) becomes
   `authorize(chief-of-staff -> founder, briefing)`. A static guard test fails if any module other than `app/policy/chain.py`
   emits a `message` event.
2. **No stranded review, every terminal path.** `planning.fail_review_closed(db, review_task)` (plan locked; if `in_review` ->
   `awaiting_founder`, verdict `unavailable`, pending approval; idempotent) is called inside `tasks.transition` when a
   `board_review` task reaches a terminal state (failed_*, cancelled), from the crash-loop reconcile dead-letter (echo.py:373),
   from control stop/cancel (control.py:49,80) and from admin dead-letter handling. Backstop: `planning.sweep_stranded()` in the
   supervisor tick closes any `in_review` plan whose review task is terminal or missing. Tests for each path + sweep.
3. **Late/retried review.** `apply_review` locks the plan FOR UPDATE and acts only if `status=='in_review'`; otherwise it is a no-op
   with audit `review.ignored`. A `board_review` task whose plan is not `in_review` cannot be moved back to READY (transition gate)
   and cannot be claimed (`claimable()` excludes board_review tasks of non-in_review plans). Test: late verdict after unavailable
   and after a terminal decision changes nothing.
4. **Gateway wiring / disabled mode.** The host builds the gateway whenever `AIORG_GATEWAY_MODE` is set (fake in CI), independent of
   `AIORG_CEO_LIVE_REPLY`; planning kinds always use it. If no gateway is available (`off`/build failure): `plan_request` ->
   plan `invalid` ("planning unavailable"), task `failed_qa`; `board_review` -> `fail_review_closed`. Nothing auto-approves.
   Test: worker with no gateway.
5. Risks section rewritten below; superseded statements removed.

## Revision 3 (after Codex plan review round 3: FAIL, 5 serious)
1. **`assign` via API.** Matrix entries carry `api: true|false`. `POST /api/messages` accepts only `api: true` entries (founder<->ceo,
   founder<->chief-of-staff chat purposes). `assign` (founder->role) and all agent purposes are `api: false` (in-process only), so
   founder->worker over the API is a 403 `chain_of_command`, audited. Test it.
2. **Executor gateway wiring.** The dev executor (echo.py:395) and host both build the gateway whenever the gateway mode is set,
   independent of `AIORG_CEO_LIVE_REPLY`. Add `off` to the accepted modes in app/config.py:19; with `off` planning fails closed
   (Revision 2 item 4). Test dev executor + fake gateway produces a plan.
3. **Completed review leaves plan in_review.** `apply_review` runs in the SAME transaction as the review task's completion, so that
   state cannot persist. Shared `planning.sweep_stranded(sessionmaker)` (own session, commits itself) is called from BOTH the supervisor
   tick and the dev executor loop and also covers completed-but-in_review. Test via both loops.
4. **Unknown outcome must not be re-sent.** Fix the gateway so `Queued` after an attempt preserves `maybe_sent` (router.py:200).
   Planning/review handlers treat an effect left in `intent` or flagged maybe_sent as `effect_unknown`: plan_request -> plan
   `invalid` ("outcome unknown", founder re-requests), board_review -> `fail_review_closed`. No automatic second call after a
   possibly-sent request (unlike the ack path). Tests: timeout-after-send then quota-block; crash with intent left.
5. **Provider pinning.** Add routes `ceo.plan: [codex_cli:default]` and `board-advisor.review: [claude_cli:opus]` ONLY (no fallback to
   other providers/models). Calls use `purpose="plan"` / `"review"`. Unavailable -> `Queued` -> bounded retry -> fail closed. The
   handler asserts `Result.provider/model` match the route and stores them on the plan (`ceo_model`, `board_model`). Supersedes
   "no new gateway routes" in Decisions. Test with scripted fallback provider: result refused, fail closed.

## Revision 4 (after Codex plan review round 4: FAIL, 3 serious)
1. **Legacy CEO sends stay gated.** Planning/review get their own admission check (`planning.gateway_for(kind)`: mode != off and a gateway
   exists); the legacy CEO ack path in `finish()` (echo.py:253) still requires `AIORG_CEO_LIVE_REPLY=true`. Building the gateway for
   planning never enables legacy replies. Test: LIVE_REPLY=false + gateway present -> `kind=work` CEO task takes the old non-sending path.
2. **No retry of invalid plan requests.** `tasks.transition` refuses `ready` for a `plan_request` task that has a plan row (any status);
   the dashboard retry returns 409 "re-ask the CEO with a new request". `apply_plan` is also idempotent on UNIQUE request_task_id
   (returns the existing plan, no second call). Test: failed_qa -> ready on an invalid plan = 409, zero provider calls.
3. **Malformed output stays distinct.** Router/live adapter keep a `malformed_response` outcome separate from `maybe_sent` unknown
   (router.py:285, live.py:136): a reply that arrived but fails parsing (incl. empty) is `Result(malformed=True)`/`MalformedOutput`
   with the call counted once. Handler maps it to invalid plan + `failed_qa` + audit (plan_request) or `fail_review_closed`
   (board_review). `effect_unknown` is only for no reply received. Tests: empty codex reply -> invalid plan, 1 call; timeout -> unknown.

## Revision 5 (after Codex plan review round 5: FAIL, 1 serious; NOT re-reviewed, D-042 rounds exhausted)
1. **Separate gateway handles.** Host builds two handles: `reply_gateway` (exactly today's behaviour: only when `AIORG_CEO_LIVE_REPLY=true`;
   the only one passed to chat (`poll_chat`, supervisor.py:119/147), briefings and the legacy CEO ack) and `planning_gateway` (built whenever mode
   != off; used only by `plan_request` / `board_review` handlers, pinned routes `ceo.plan` / `board-advisor.review`). Planning prompts contain only
   the request task text. Chat, briefing and ack code never receive `planning_gateway`. Test: LIVE_REPLY=false + planning gateway present -> chat
   and briefing make zero provider calls (fake gateway call counter).

## Revision 6 (after Codex plan review round 6: FAIL, 1 serious; written by a `fable` subagent per the pre-approved escalation)
1. **`off` is refused at the single choke point, not by callers.** `build_registry(mode)` (app/gateway/providers/registry.py:5) becomes an exact
   match: `fake` -> fake providers, `live` -> `live_providers()`, anything else raises `GatewayDisabled(GatewayError)` (new, app/gateway/types.py).
   The fall-through `return dict(live_providers())` is removed. `build_gateway()` (factory.py:16) raises `GatewayDisabled` when mode is `off`.
2. **One helper builds both handles.** New `factory.build_handles(halted) -> (reply_gateway|None, planning_gateway|None)`: mode `off` -> `(None, None)`
   whatever `AIORG_CEO_LIVE_REPLY` says; otherwise planning = `build_gateway()`, reply = same object if `ceo_live_reply` else `None`. Supersedes
   Revision 5's reply rule with "LIVE_REPLY=true AND mode != off". Only callers: host.py:83 and dev executor echo.py:396-399. Host logs
   "gateway off: live replies ignored" for off + LIVE_REPLY=true.
3. **Other build sites.** `echo.main()` `--once` (echo.py:457) and `cli.smoke` (cli.py:22) catch `GatewayDisabled` before claiming a task or calling,
   print "gateway is off", exit 2. A static guard test fails if `Gateway(` or `live_providers` is referenced outside factory.py / registry.py / providers/live.py.
4. **Launchers.** scripts/run-worker.sh:15 and scripts/gateway-host.sh:11 become `export AIORG_GATEWAY_MODE="${AIORG_GATEWAY_MODE:-live}"` so `off` is reachable.
5. **Unknown modes.** `gateway_mode: Literal["fake","live","off"]` (config.py:21) makes Settings() raise on anything else (fail closed); item 1 is the backstop.
   Mode is read at process start; changing it needs a restart.
6. **Tests** (fake call counters; `live_providers` monkeypatched to raise): (a) registry/build_gateway for off/bogus -> GatewayDisabled; (b) build_handles matrix
   (off+true, off+false, fake+true, fake+false), Settings(gateway_mode="OFF") invalid; (c) off+LIVE_REPLY=true through chat, briefing, kind=work CEO ack, plan_request,
   board_review -> zero provider calls, zero model_usage rows, plan invalid + failed_qa, review fail_review_closed; (d) same via dev executor loop and `--once`/smoke
   (exit 2, task stays ready); (e) fake mode unaffected, existing worker/chat/briefing tests unchanged; (f) shell test: off survives both launchers, unset -> live.

## Risks / open (final)
1 founder-created tasks go through `authorize` with explicit founder purposes (no exemption). 2 `POST /api/messages` sender is
fixed to `founder`; agent-originated sends are in-process only until S09 gives agents credentials. 3 failed/cancelled dependency
leaves dependents unclaimable (shown as blocked; low). 4 keyword floor over-flags (costs clicks only). 5 evidence relevance beyond
sender linkage is not machine-checkable (low). 6 policy provenance = file hash + git history (low). 7 touching claim_one /
supervisor needs dispatch-path tests.
