# Headless enhancement plan (2026-12-16, queued as Phase G)
Slice ids: H0=S16, H1=S17, H2=S18, H3=S19, H4=S20, H5=S21, H6=S22, H7=S23 (see `docs/TASKS.md` Phase G). Decisions: D-054, D-055.

Source: evaluation of 2026-12-16 (scores: function 4, loops 5, context 6.5, visibility 5, config 3, Claude+Codex 5).
Founder answers, 2026-12-16:
- autonomy is a Settings option, **default fully headless**;
- real code work on **ai-org plus registered repos**, through one engine (the build runner is merged in);
- **Codex is the Chief of Staff**: the Claude CEO drafts, talks it through with the CoS and approves the final plan; the founder can read the conversation and judge whether it helps; it must be fast;
- the paid API is used **only when subscription quota runs out**.

Order: H0 > H1 > H2 > H3 > H4 > H5 > H6 > H7. Each slice follows CLAUDE.md (tiers, test and review budgets).
New decision D-054 replaces D-044: plan approval follows the autonomy setting. It also replaces D-048: Codex is no longer QA; it is the CoS.

## Global test and speed rules (all slices)
- **Order of checks:** cheap checks before model checks. Lint, types and targeted tests must pass before any model review is called; a red check goes back to the coder without spending a QA call.
- **Test selection:** a changed-files-to-tests map (`pytest-testmon`, or an import-graph fallback) for targeted runs. The full suite runs once, at merge.
- **Suite speed target:** full pytest from 11 to 6 min or less (`-n auto`, a Postgres template database cloned per worker instead of migrating, slow tests marked). Playwright gets a smoke subset of 2 min or less on any `web/` change; the full set runs at merge.
- **Loop guards** (build runner and runtime alike):
  - at most 3 review rounds; round 1 reviews the full diff, later rounds only verify the listed defects against the repair diff;
  - each defect gets a fingerprint (file + class + normalised issue), and the same fingerprint twice means escalate, not repair;
  - if the diff did not change between rounds, stop;
  - a defect in code the change did not touch is filed in the backlog and never blocks.
- **Runtime targets:**
  - plan deliberation p95 of 3 min or less;
  - a simple code task from start to merge-ready in 15 min or less;
  - QA passes the first round 70% of the time or more;
  - fewer than 1.3 model calls per completed step, for non-code steps.

## H0: Headless blockers (T0, founder hands + 1 short session)
- Founder: run `claude auth login` (expires 2026-12-18 to 21) and `codex login status`; push `main` and tags to origin.
- Session: add a sign-in check for both CLIs to the health tick. Alert 72 h before expiry or on the first auth failure, and show a red card on Health.
- Tests: unit tests for the expiry parser and alert thresholds (fake clock).
- You'll see: a "CLI sign-in" card on Health with days left.

## H1: Settings for autonomy, budgets and prompts (T2: policy engine)
- `autonomy_level`: `headless` (default) | `risk_gated` | `approve_all`. Governance reads it instead of `founder_min_risk` and `board_review_min_risk`.
  - **Hard floor** (still stops in headless; recommended, founder to confirm): spend past the hard cap, reading secrets, root steps, deleting production data, sending anything outside under the founder's name.
- **Budgets** (in Settings, validated):
  - max review rounds;
  - max repair rounds;
  - max coder turns and timeout;
  - parallel coders (default 2 on this 4-CPU box);
  - CoS deliberation rounds (default 1, max 2);
  - per-role model route overrides, picked from `model_policy.yaml` options (no YAML edit or redeploy).
- **Prompts as data:** move `CODER_PROTOCOL`, `QA_PROTOCOL`, `ANSWER_PROTOCOL` and the CEO, CoS, Board and chat instructions into a versioned `prompts` table, seeded from today's text.
  - Settings shows the current text, version history, a diff and "reset to default";
  - each change is audited, and every model call records the prompt version it used;
  - fix the "he" in the corrections prompt (use "the founder").
- **Tests:**
  - a governance table test: every autonomy level against every risk level, plus each hard-floor item;
  - prompt version pinning: an in-flight run keeps its version;
  - invalid budget values are refused with a 422;
  - Playwright for the Settings page.
- You'll see: Settings > Autonomy, Budgets and Prompts tabs; the task page shows "auto-approved (headless)".

## H2: Visibility (T1)
- **Agent detail live:** CLI calls switch to `--output-format stream-json` (Claude) and the existing `--json` stream (Codex). The gateway turns each tool use into a short `run.step` event: tool, file path or command name, duration, result ok/fail. No file contents and no outputs. Events are batched (1 s), so the database is not flooded.
- **Activity page** (`/activity`): one live log for all roles, tasks and runs, filtered by role, task, kind or severity. Each line links to its task or record.
- **Org page:**
  - each role shows idle, working (with task title, step and elapsed time) or waiting (why: quota, approval, question, sandbox);
  - running sub-steps (coder, QA, test run) appear under their role.
- **Task timeline:** a strip per run (deliberation, coding, tests, QA rounds) with durations and tokens.
- **Build work in the dashboard:** until H5 retires the runner, the build runner writes its start and end lines to a `build_runs` table; after H5 the work runs as org tasks anyway.
- **Tests:**
  - stream parsing against recorded fixtures (Claude and Codex);
  - the batching limit;
  - the redaction test: no file contents in `run.step`;
  - Playwright for `/activity` filters and live updates;
  - an Org page status test.
- You'll see: open `/activity` and watch the coder's "Edit app/x.py · Bash pytest tests/test_x.py (4.1 s, ok)".

## H3: Claude CEO + Codex Chief of Staff deliberation (T2: plan governance)
- **Routes:**
  - `ceo.plan`: `claude_cli:opus`, falling back to `claude_cli:sonnet`, then `anthropic_api` (overflow only);
  - `chief-of-staff.review`: `codex_cli:default`, falling back to `claude_cli:sonnet` in a fresh context, labelled "same-vendor";
  - Board: off in `headless`; on for high risk in `risk_gated` and for every plan in `approve_all`.
  - Role cards and the Org chart are updated to match.
- **Protocol** (bounded, structured JSON at every step):
  1. The CEO drafts the plan: steps, owner role, risk, what counts as done.
  2. The CoS critiques it: at most 5 points, each `{severity, step, issue, suggestion}`. Its prompt holds only the request and the draft, which keeps it small and fast.
  3. The CEO writes the final plan and marks every point `accepted` or `rejected`, with a one-line reason, then **approves (stamps)** it. The stamp needs a response on every point.
  4. One round by default; a second only if the CoS rated a point `blocker` and the CEO rejected it. The CoS timeout is 120 s. If the CoS is unavailable or out of quota, the CEO stamps alone and the plan is marked "not reviewed by CoS". This never blocks.
- **Visibility:** a "Deliberation" tab on the plan or task page shows the draft, the critique, the final plan, a step diff, the accept or reject marks with reasons, latency and tokens. The founder can rate each CoS point 👍/👎.
- **Effectiveness** (Usage page card and weekly review line):
  - share of CoS points accepted;
  - share of plans changed;
  - added latency p50/p95, and Codex calls used;
  - downstream outcomes for plans the CoS changed versus not: QA first-pass rate, failed steps, founder corrections;
  - founder 👍 rate.
  - Recommendation rule: if acceptance stays under 15% and outcomes show no difference after 30 plans, the weekly review suggests turning the CoS off or narrowing it to high-risk plans.
- **Tests:**
  - deliberation state machine with fake providers: happy path, CoS timeout, CoS quota, unreadable CoS reply, CEO skipping a point (refused), second-round trigger;
  - Codex quota accounting;
  - metric queries against seeded rows;
  - Playwright for the Deliberation tab.
- You'll see: every plan shows the CEO–CoS exchange; the Usage page shows whether the CoS is worth it.

## H4: Loop-proof engineering pipeline and QA (T2)
- **Cheap checks first:** a sandboxed lint, type and targeted-test step runs before any QA call; a red result goes back to the coder.
- **QA:** Claude Opus in a fresh context with read-only tools over the clone (Read/Grep/Glob, running tests, `git diff`), so it can check claims instead of guessing from a diff. Codex is not in QA (D-054).
- **Repair rounds:** verify-only, fingerprint dedup and the no-progress stop (global rules above). Pre-existing defects become backlog tasks.
- **Warm repair rounds:** the coder's session is kept per task (`--session-id` / `--resume` inside the task's own sandbox clone). A repair round resumes it instead of exploring the repo again. The session is dropped at task end.
- **Plan steps start coding (fixes F1):** a step owned by an engineering role becomes a `code` task. In `approve_all` mode this waits for the founder.
- **Tests:**
  - a scenario where a defect repeats, leading to escalation;
  - a scenario where the diff does not change, leading to a stop;
  - a verify round raising a new out-of-scope defect, which is filed in the backlog and does not fail the round;
  - QA tool allowlist denial;
  - a resume-session test with a fake CLI;
  - a plan step leading to a code task, end to end with fakes.
- Speed check: the S14 scenario's wall time and model calls are recorded before and after; the target is 30% fewer calls.

## H5: One engine for real repositories (T2: sandbox, repos)
- **Repo registry** (Settings > Repositories): ai-org plus GitHub repos over a per-repo deploy key. Each repo records:
  - its test, lint and install commands;
  - its default branch;
  - its merge mode: `pr` (default for outside repos) or `local-merge`;
  - its deploy hook (ai-org: RUNBOOK §4 with automatic rollback if the health check fails).
- **Workspaces:**
  - **Clone:** a git worktree per task from a cached bare clone.
  - **Dependencies:** installed in a separate step with network to package indexes only; coding runs with no network, as today.
  - **Parallel tasks:** at most the "parallel coders" budget.
- **Repo context:** the coder gets the repo's `CLAUDE.md` through `--append-system-prompt`, not `--setting-sources`, so no hooks or permissions are loaded, plus the repo context pack (H6).
- **Build runner retired:**
  - an importer turns `TASKS.md` slices into org engineering tasks (dependencies kept);
  - `build-runner.service` is disabled after one slice runs end to end inside the org;
  - founder root step: disable the unit.
- **Tests:**
  - workspace isolation (no other task's branch reachable);
  - the install step's network allowlist;
  - deploy-key scoping;
  - PR creation against a local bare "remote" fixture;
  - the importer against today's `TASKS.md`;
  - one live smoke test on a throwaway GitHub repo.
- You'll see: Tasks > New > pick a repository; the run ends with a PR link or a merged commit.

## H6: Context engineering to 10/10 (T1)
- **Prompt caching** on `anthropic_api`: `cache_control` on the constitution, role card and policy prefix, which is already ordered first. Cache read and write tokens go in the ledger.
- **Context pack per repo:** the repo's `CLAUDE.md`, a generated map of 2k tokens or less (modules, entry points, test layout), and a "lessons" list. The pack is rebuilt only when the default branch changes.
- **Lessons:** QA defect classes that recur 3 times or more are suggested as coder lessons. They are added automatically in headless mode and capped at 20 lines.
- **Measured budgets:**
  - every call logs prompt tokens per part kind;
  - the estimator is tuned against real counts;
  - a "Context" card shows average prompt size per role, cache hit rate and the top contributors.
- **Builder context:**
  - `CLAUDE.md` is trimmed to rules only (superseded D-042 and cap exceptions move to `DECISIONS.md`);
  - the 60-line handoff limit stays;
  - an explorer summary is cached per slice.
- **Tests:**
  - cache-prefix ordering stays stable byte for byte across calls (snapshot);
  - the ledger records cache tokens;
  - the map generator holds its size limit;
  - the lessons limit and dedup.
- Targets: cache hit rate of 60% or more on API calls; repair-round prompts 40% or more smaller than round 1.

## H7: Headless operations (T1)
- **Watchdog:** a task with no events for 2× its timeout is reported as stuck and requeued once, then dead-lettered with an alert.
- **Daily digest** (Notion/ntfy once set up): done, failed, waiting on the founder, spend, CoS effectiveness, auth expiry.
- **Off-machine copy:** a nightly `git push` of `main` and tags; a nightly encrypted backup to the off-machine destination once named (G7).
- **Tests:** watchdog fake-clock tests; digest content from seeded rows.

## Open questions: decided (D-055, under D-045)
Hard floor as proposed in H1; ai-org deploys itself with automatic rollback (can be turned off); no outside repo by default, PRs never auto-merged; install step reaches package indexes only. The founder may change any of these.
