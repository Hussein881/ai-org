# Vertical Slices: Build Queue
Version 2.1. Markers: `[ ]` pending · `[~]` in progress · `[x]` verified with independent review · `[!]` blocked · `[?]` needs founder · `[-]` deferred to the Project backlog (the runner skips it; not mandatory for completion; D-038).
Rules: one fresh Claude Code session per slice (the runner starts it). Read only this slice's section plus its `Read:` list. Tiers and loops are defined in CLAUDE.md. Every slice ends with something visible in the dashboard.

| Phase | Slices | Milestone you'll notice |
|---|---|---|
| A. See it | S00 to S02 | The org chart is live in your browser; build goes hands-free |
| B. Runs by itself | S03 to S04 | Org survives reboot; real models answer; fuel gauges show quota |
| C. Organization basics | S05, S05b, S07 | Constitution, status briefing and alerts in Notion; a Today dashboard; you can chat with the org |
| D. Governs itself | S08 to S12 (S11 merged into S10) | CEO/Board debate, chain of command, coding+QA, corrections → policy with a weekly review, and the flow you use to add departments and projects |
| E. Hardened and audited | S13 to S14 | Backups, private access, final evidence report |
| G. Headless | S16 to S25 | Autonomy dial, Activity page, CEO + Codex CoS deliberation, loop-proof QA, real repos, context metrics |

---
## Phase A: See it

### S00: Preflight and build runner `[x]`
Tier T1, **human-watched (interactive)** · Model `sonnet` · Review: founder reads the preflight report · Depends: bootstrap done (`docs/state/bootstrap.md`, see docs/BOOTSTRAP.md)
Founder gate: G1 (partial rule: install only items that don't run code if unanswered)
Read: `docs/state/bootstrap.md`, `docs/SETUP.md`, `docs/PROVIDERS.md §What S00 must verify`, `docs/AUTONOMY.md`
Skills: K5 K6 K7 K8 K19 (supply-chain) K20 (scanner). Installs and pins K1 to K22 after your OK  (IDs in SETUP §3)
- [ ] Machine checks (reuse `docs/state/bootstrap.md`; re-check only what it marked FAIL or NEEDS ANWAR) (OS, CPU/RAM/disk, clock, DNS, Tailscale up, Docker/rootless status, Python 3.12 (uv), git, sudoers rule (`sudo -n -l`), env clean (`scripts/check-env-clean.sh`), ports, backup path, secret-file permissions). No secret values printed.
- [ ] Provider checks from PROVIDERS.md; record model IDs, plan, limits, and any terms change. Live key checks go through the one-shot `aiorg-keycheck.service` (below): `sudo -n systemctl start aiorg-keycheck.service`, then read `/srv/aiorg/artifacts/keycheck.txt` (PASS/FAIL per provider, never values). Until the founder installs the unit, mark those rows UNKNOWN, not FAIL. Write `docs/state/preflight.md`.
- [ ] Repo scaffold: layout from ARCH §Repo layout (empty packages), `pyproject.toml`, ruff/mypy/pytest config, `.gitignore` (secrets, artifacts, `.env*`), pre-commit with a secret scanner (e.g. gitleaks).
- [ ] Install the plugins and skills from SETUP §3 that gate G1 allows (project scope, pinned commits, `skills/registry.yaml` with provenance); read `SKILL.md` and `scripts/` and run `skill-scanner` on every non-Anthropic skill first; skip and report any that fail or that you haven't approved.
- [ ] `.claude/agents` and `.claude/commands` are already in place (v2.1 packaging); extend the bootstrap `.claude/settings.json` into the full allowlist (edit within repo; `Bash` for `pytest`, `ruff`, `mypy`, `uv`, `npm`/`npx` (incl. `npx playwright`), `git` (no push --force), `docker compose`, `alembic`, `curl localhost`, `codex exec --sandbox read-only`, `systemctl status`/`is-active`, the exact `sudo -n systemctl` lines already there); deny everything else. Keep the `env`/`printenv` denies.
- [ ] Write `scripts/build-runner.sh`, `scripts/ops/keycheck.sh` and three **system** units in `scripts/ops/systemd/` (D-036), then print **one** sudo command for the founder that installs them (founder runs it while watching S00):
  - `build-runner.service`: `User=aiorg`, `EnvironmentFile=/srv/aiorg/secrets/notify.env` **only**, `ExecStart=/usr/local/lib/aiorg/build-runner.sh` (root-owned copy, so a slice can't edit its own supervisor; S00 records that changing the runner means the founder re-installs it), `Environment=XDG_RUNTIME_DIR=/run/user/<aiorg uid> DOCKER_HOST=unix:///run/user/<aiorg uid>/docker.sock`, `After=network-online.target user@<uid>.service`, `Restart=on-failure`, `WantedBy=multi-user.target`, logs via `StandardOutput=append:/srv/aiorg/artifacts/logs/build-runner.log`. Enabled, not started.
  - `aiorg-worker.service`: same shape, `EnvironmentFile=` both env files, `ExecStart=/home/aiorg/ai-org/scripts/run-worker.sh` (a stub that logs "not implemented" and exits 0 until S04 replaces it). Enabled now so S04 needs no root step.
  - `aiorg-keycheck.service`: `Type=oneshot`, `User=aiorg`, both env files, `ExecStart=/usr/local/lib/aiorg/keycheck.sh` (root-owned copy): one minimal authenticated request per provider, writes `provider: PASS|FAIL <http status>` to `/srv/aiorg/artifacts/keycheck.txt`, never values or response bodies.
  - The sudo command: `install -o root -g root -m 0755` the two scripts to `/usr/local/lib/aiorg/`, `install -m 0644` the units to `/etc/systemd/system/`, `mkdir -p /srv/aiorg/artifacts/logs` (owned by aiorg), `systemctl daemon-reload`, `systemctl enable build-runner.service aiorg-worker.service`. Nothing else.
  Dry-run the runner on a no-op slice.
- [ ] Update `docs/state/HANDOFF.md` (bootstrap already initialized it).
**Acceptance:** preflight report with every check PASS/FAIL/UNKNOWN; runner dry-run moves a dummy slice `[ ]→[x]` and back; with a planted fake key variable in the runner's environment the runner refuses to launch `claude` and marks the slice `[!]` (test); keycheck rows PASS or UNKNOWN (unit not yet installed); no secrets in git (scanner passes). Missing prerequisites are marked `[!]` with the exact fix.
**What you'll see:** `docs/state/preflight.md` in the repo, and `systemctl status build-runner` (stopped until you start it after S01).
**Gate:** no hands-free running until you've read the preflight report.
**Closed 2026-11-24 by founder override (option C):** merged with Codex review FAIL x4; `scripts/build-runner.sh` is NOT approved for hands-free use (open defects in docs/state/slices/S00.md). Run S01 by hand; finish and re-review the runner before `systemctl start build-runner`.

### S01: Walking skeleton with org chart `[x]` (review partial, see slice record)
Tier T1, **human-watched** · Model `sonnet` (effort high), `frontend-design` skill for the visual direction · Review `codex` · Depends S00
Founder gate: G2, only if `docs/state/bootstrap.md` shows rootless Docker FAIL
Read: ARCH §Topology §Stack §UI §Security
Skills: K1 K9 K10 K11 K12 K13 K14 K15 K16 K17 · review K2 K20 (find-bugs) · finish K18  (IDs in SETUP §3)
- [ ] Docker Compose: `postgres`, `api` (multi-stage image: Node stage runs `vite build`, runtime stage is Python + the static `dist/`), health checks, volumes, memory limits. Alembic baseline migration with `roles`, `role_versions`, `events`, `users`.
- [ ] Founder login (single account, argon2, secure cookie, CSRF); bind to Tailscale IP.
- [ ] React app scaffold in `web/` (Vite, TypeScript strict, Tailwind, shadcn/ui init, TanStack Router/Query, ESLint, Vitest), OpenAPI → TS type generation wired into the build.
- [ ] Seed roles from `roles/*.yaml` (the PROJECT.md org). **Org chart page** with React Flow: custom role-card nodes (name, model badge, status ring, all "idle" for now), ELK auto-layout, zoom/pan/minimap; click → shadcn drawer with the role card.
- [ ] Visual direction via the `frontend-design` skill: Tailwind theme tokens, light and dark mode; responsive list view for phones.
- [ ] Playwright smoke: login → org chart renders all roles → drawer opens.
**Acceptance:** `docker compose up --build` clean on the Lenovo (build time and peak RAM recorded); health green; unauthenticated request denied; smoke passes on desktop and phone viewport; UI quality gate passes (VALIDATION §UI quality gate); idle RAM recorded.
**What you'll see:** open `http://<lenovo-tailscale-name>:8000`, log in, see your company's org chart.
**Then:** you run `sudo systemctl start build-runner`. From here the build is hands-free.

### S02: Tasks, events and live status `[x]` (review partial, see slice record)
Tier T1 · Model `sonnet` · Review `codex` · Depends S01
Read: ARCH §Data model §State machine §UI
Skills: K9 K10 K11 K12 K13 K14 K15 K16 · review K2 K20 · finish K18  (IDs in SETUP §3)
- [ ] Tables: `projects, tasks, runs, events, audit_log`. State machine with validated transitions (incl. `awaiting_info`).
- [ ] Task intake form ("Assign to CEO"), task board page, task detail with event timeline.
- [ ] **SSE stream** feeding TanStack Query: org chart status rings, animated React Flow edges and an activity ticker update live.
- [ ] A fake "echo" worker loop (in-process, no LLM) that picks up a task, sets the CEO card to *working*, emits events, and completes it. Proves the end-to-end loop visually.
**Acceptance:** submitted task keeps ID/status across browser refresh and `docker compose restart`; invalid transition rejected; SSE reconnects after api restart.
**What you'll see:** submit a task and watch the CEO card pulse, the ticker scroll, and the task move across the board.

**Phase A milestone:** tag `phase-a-done`; runner posts a milestone page to the Notion inbox (or just logs, if Notion isn't configured yet).

---
## Phase B: Runs by itself

### S03: Model gateway, usage ledger, fuel gauges `[x]` (closed with S04; founder-accepted deferral, see slice record)
Tier **T2** · Plan `opus` (written), implement `sonnet` · Review `codex` + adversarial tests · Depends S02
Founder gate: G3
Read: ARCH §Gateway §Security, `docs/PROVIDERS.md` (all), `docs/MODEL_POLICY.md Part B`
Skills: plan K4 · K15 K16 · review K2 K3 K19 (differential) · finish K18 (incl. TDD)  (IDs in SETUP §3)
- [ ] Gateway interface, router, fallback chain, `data_class` enforcement, redaction, prompt-assembly order.
- [ ] CLI providers (`claude_cli`, `codex_cli`) run in a scrubbed environment like the build runner's (`env -i` allowlist), since the worker holds the API keys: otherwise `claude -p` bills the API and the CLIs can see keys. Test: a planted fake key variable never reaches a CLI subprocess.
- [ ] Providers: `fake`, `claude_cli`, `codex_cli`, `anthropic_api` (enabled within the $30 cap), `gemini_api`, `openrouter_free`; `openai_api` present but disabled by policy.
- [ ] `model_usage` + `provider_quota` ledger, envelopes from MODEL_POLICY, reset-time tracking, 429 handling (queue until reset).
- [ ] Top-bar **fuel gauges**; role drawer shows model + calls today.
- [ ] Replace the echo worker's reply with one real `claude_cli haiku` call (a one-line CEO acknowledgement), behind a feature flag.
**Acceptance:** `founder_private` request routed to a free tier is refused (test); exhausted envelope falls back then queues (test with fake clock); redaction removes a planted fake secret from prompt and logs; ledger never fabricates tokens (NULL when unknown); one live smoke call per enabled provider recorded.
**What you'll see:** gauges for Claude (subscription and API spend), Codex, Gemini, OpenRouter; the CEO replies to your task in real words.

### S04: Durable worker and restart safety `[x]` (review FAIL; founder deferred open items to plans/post-implementation-checks.md)
Tier **T2** · Model `opus` · Review `codex` + crash tests · Depends S03
Read: ARCH §Recovery §State machine §Stack, `docs/AUTONOMY.md §Stop and resume`
Skills: plan K4 · K15 K16 K17 · review K2 K3 K19 · finish K18 (incl. TDD)  (IDs in SETUP §3)
- [ ] Procrastinate worker behind the `aiorg-worker.service` system unit S00 installed (host, `User=aiorg`; replace the `scripts/run-worker.sh` stub; control it with the `sudo -n systemctl … aiorg-worker.service` lines), running up to 2 agent processes concurrently with a free-RAM guard; job locks, retries with backoff, dead-letter, idempotency keys, `external_effect` records, heartbeats/leases, periodic-task scheduler.
- [ ] Restart reconciliation for abandoned runs. Emergency stop (`/admin/stop` + `aiorgctl stop`) that halts new work within 5 s.
- [ ] Dashboard: worker heartbeat indicator, dead-letter list, "stop everything" button (confirm dialog).
**Acceptance:** kill -9 worker mid-run → task resumes once, no duplicate effect; reboot test → services return, queue intact, nothing falsely `completed`; emergency stop verified.
**Reboot test procedure (sudoers rule D-036):** commit, write in HANDOFF "S04 reboot test pending: verify after boot" and what to check, add `"Bash(sudo -n systemctl reboot)"` to the allowlist on the slice branch, then run it. The session dies with the machine; `build-runner` (enabled) comes back and resumes S04 (`[~]`) in a fresh session, which verifies and removes that allow entry again. Interactive tmux sessions do not survive the reboot.
**What you'll see:** a green "worker alive" dot; reboot the laptop and watch everything come back.

**Phase B milestone (hands-free runtime):** tag `phase-b-done`; Notion milestone page.

---
## Phase C: Organization basics (right after hands-free)

### S05: Constitution, Chief of Staff status briefing, alerts `[x]` (review partial; phone mention failed, ntfy pending founder config; see slice record)
Tier T1 · Model `sonnet` · Review `codex` · Depends S04
Founder gate: G4 (Constitution)
Read: ARCH §Memory §Briefing and alerts §Gateway, SETUP §2 (Notion)
Skills: K9 K11 K14 K15 K16 K21 · review K2 K20 · finish K18  (IDs in SETUP §3)
- [ ] `constitution/founder.md` v1 drafted **from the template in SETUP §Constitution** (founder fills it); versioned in DB; injected in every gateway prompt prefix; editable on a Settings page with version history.
- [ ] Chief of Staff **morning status briefing** (scheduled 06:30, configurable): overnight events and exceptions, task progress, blocked work, quota/spend status, decisions needed. Briefing page with history. Sections come from a small **briefing-section registry**, so a project added later (S12 flow, Project backlog) plugs in its own section without changing the briefing code. No news, jobs or other project content in this slice (D-038).
- [ ] Alerts and delivery (ARCH §Briefing and alerts): `alerts` + `outbox` tables; Notion **AI Org Inbox** mirror (create properties, write pages, @-mention founder on action items, retry on failure); optional ntfy for `critical`; quiet hours; dashboard bell.
- [ ] Deterministic QA for briefing: every item links to its evidence record (event, task, ledger row), no duplicates, times within the window.
**Acceptance:** a briefing is generated by the scheduler (not by hand) on two consecutive mornings; a test alert appears in the Notion inbox and the mention notifies the phone (if mentions via the API don't notify, record it and enable ntfy for action items); a Notion outage doesn't block the briefing; every item links to evidence; a fixture section registered in a test appears in the briefing; `founder_private` content never hits a free-tier provider (ledger check).
**What you'll see:** a status briefing page in Notion at 06:30, and the Chief of Staff card lighting up on the org chart when it's written.

### S05b: Dashboard refresh `[x]` (added by founder 2026-11-30; runs before S07)
Tier T1 · Model `sonnet` · Review `codex` · Depends S05
Read: ARCH §UI, VALIDATION §UI quality gate; current screenshots in artifacts/screens/S01-S05 (gitignored, local only)
Skills: K1 K9 K10 K11 K13 K14 + design:design-critique, design:accessibility-review · review K2 K20 · finish K18  (IDs in SETUP §3)
Why: the dashboard works but reads as an admin tool. S07 adds a chat panel to every page, so the layout is fixed first.
- [ ] Visual direction via `frontend-design` (K1): type scale, spacing, hierarchy, refined tokens in light and dark; keep the status-* tokens. Run `design:design-critique` on the current screenshots first and record the top findings in the slice record.
- [ ] App shell: sidebar navigation on desktop, compact menu (shadcn Sheet) on phones; header keeps only worker status, Stop everything, alerts bell and a user menu (theme + sign out). Fuel gauges move to one compact "Fuel" control with a popover holding the full per-provider gauges (no truncated labels). Leave room for S07's chat panel (a right-side slot).
- [ ] **Today** home page (new default route `/`; org chart moves to `/org`): decisions needed (action-needed alerts + tasks awaiting founder), the latest briefing summary with a link, what's running now (roles working, tasks running), quota/spend today, recent activity. Uses existing endpoints; add a read-only API only if needed (regenerate types).
- [ ] Org chart: cards show the role's current task or last activity and calls today; provider/model chip moves to the drawer; quieter minimap; the canvas fits the content.
- [ ] Tasks board: relative timestamps on cards, search by title, filter by assignee/status, Done column limited to the most recent 20 with "show all".
- [ ] Settings: Markdown preview of the constitution next to the editor (no raw HTML rendered).
- [ ] Every changed page keeps loading/empty/error states, keyboard access, phone layout, no console errors; axe clean.
**Acceptance:** `design:accessibility-review` and `web-design-guidelines` pass on Today, Org, Tasks, Briefings, Settings (findings fixed or recorded); Playwright smoke updated for the new routes passes serially; before/after screenshots desktop + phone in light and dark in artifacts/screens/S05b; no API or behaviour change beyond the optional read-only endpoint; vitest + tsc + eslint clean.
**What you'll see:** opening the dashboard lands on a Today page that says what needs you; a calmer header and sidebar; org cards that show what each role is doing.

### S06: (moved to the Project backlog) `[-]`
Career intelligence is a project, added after the organization is formed (D-038). See **Project backlog: P2** at the end of this file. Nothing depends on S06.

### S07: Chat with the organization `[x]`
Tier T1 · Model `sonnet` · Review `codex` · Depends S05b
Read: ARCH §Channels and chat §Memory
Skills: K9 K11 K12 K14 K16 · review K2 K20 · finish K18  (IDs in SETUP §3)
- [ ] Chat panel on every page; default recipient Chief of Staff; `@CEO` routing. Conversation persisted.
- [ ] Grounded answers through read tools over DB (tasks, briefings, events, quota); "create task", "approve", "correct this" intents (correct just records for now; S10 makes it policy).
- [ ] Haiku for quick replies, Sonnet when the ask needs synthesis.
**Acceptance:** "what happened overnight?" answer cites real events; "ask Engineering to look at X" creates a task visible on the board; no answer invents a task or number (tested with fakes).
**What you'll see:** you talk to your company from your phone.

**Phase C milestone:** tag `phase-c-done`; Notion milestone page. The runner continues straight into Phase D (founder decision D-030).

---
## Phase D: Governs itself

### S08: CEO planning, chain of command, Board Advisor, approvals `[x]` (Claude reviewer r18 PASS_WITH_NOTES; lows accepted per D-043)
Tier **T2** · Model `opus` · Plan `opus`, implement `opus` (supervisor 2026-12-15: T2 repairs on opus, per CLAUDE.md) · Review `reviewer` (Claude, D-048) + adversarial tests · Depends S07
Read: ARCH §Chain of command §Governance §Channels and chat, PROJECT §Operating principles 1 to 6
Skills: plan K4 · K9 K11 K13 K15 K16 · review K2 K3 K19 · finish K18 (incl. TDD)  (IDs in SETUP §3)
- [ ] CEO (codex_cli) turns founder requests into schema-validated plans, task cards, dependencies; classifies risk and major/minor.
- [ ] Board Advisor (claude_cli opus) reviews CEO plans above a risk threshold: agree / prefer-alternative / **strong disagreement → founder decision card + alert**.
- [ ] `comm_matrix` enforcement on all messages; QA/EA/Board direct-to-founder escalation with evidence and rate limits.
- [ ] Approvals queue page; founder approve/reject with reason; denial persists.
- [ ] Org chart animates message edges; escalations flash red.
**Acceptance:** a disallowed message (e.g. worker → founder) is rejected and audited; strong disagreement produces a founder decision; high-risk plan cannot proceed unapproved; malformed CEO output rejected.
**What you'll see:** CEO and Board debating on your org chart, and a decision card when they truly disagree.

### S09: Engineering pipeline (coding worker + independent QA) `[x]`
Tier **T2** · Model `opus` · Review `reviewer` (Claude, D-048) (D-047 budget) + sandbox-escape tests · Depends S08
Read: ARCH §Isolation §State machine §Recovery, `docs/VALIDATION.md`
Scope note (D-047): one toy repo, one worker at a time; no UI beyond the task detail diff + verdict and the chart animation already built.
Skills: plan K4 · K15 K16 · review K2 K3 K19 · finish K18 (incl. TDD)  (IDs in SETUP §3)
- [x] Engineering Director dispatches task cards to a coding worker: `claude -p --model sonnet` in a per-task worktree as `aiorg-coder`, explicit allowedTools, turn cap, timeout. (D-050: bubblewrap sandbox + per-task clone instead of the `aiorg-coder` user)
- [x] QA: codex_cli read-only review + deterministic test run; defects linked; ≤2 repair rounds; completion gate.
- [x] `awaiting_info`: worker can ask its director a question instead of guessing.
**Acceptance:** seeded trivial feature implemented, tested, committed on a branch; deliberately defective change rejected, repaired, re-verified; worker cannot read `/srv/aiorg/secrets` or another worktree (test); retry exhaustion → `failed_qa`, never `completed`.
**What you'll see:** assign "add a feature to <toy repo>" and watch Engineering → worker → QA on the chart, with the diff and verdict.

### S10: Founder corrections become policy, with a weekly review `[x]`
Tier T1 · Model `sonnet` · Review `reviewer` (Claude, D-048) · Depends S08
Founder gate: G6a (P-4 Notion approvals; if YES, also read CHANGES.md §P-4)
Read: ARCH §Governance §Memory
Skills: K9 K11 K15 K16 · review K2 K20 · finish K18  (IDs in SETUP §3)
- [x] Versioned `policies` with diff view and one-click revert.
- [x] "Correct this" on decisions, classifications, messages, briefing items → Chief of Staff drafts a policy or Constitution diff → applied as new version approved by the correction → founder notified with the diff. (Constitution lines wait for approval, D-051; no button for agent-to-agent messages: accepted low.)
- [x] Later prompts cite the policy version; CEO major/minor misclassification corrected by founder updates the classification rule.
- [x] (from S11) Weekly review, scheduled (default Sunday 18:00): Chief of Staff writes one page from the ledger and events (QA failure rate, repairs, quota use, corrections, escalations) with up to 3 proposed improvements; each proposal goes to the approvals queue. No multi-role meeting, no pgvector (D-047).
**Acceptance:** a correction changes the next run's behavior in a test (e.g. "leave quota status out of the briefing unless a provider is above 80%" changes the next briefing); revert restores prior version; agents cannot change governance by themselves; the weekly review runs from the scheduler with real numbers and its proposals need founder approval.
**What you'll see:** "Correct this" buttons, a Policies page showing your corrections as versions, and a Sunday review page.

### S11: Weekly lessons-learned meeting `[-]` (merged into S10 as a lighter weekly review, D-047)
Tier T1 · Model `sonnet` · Review `reviewer` (Claude, D-048) · Depends S10 · **Not built separately; kept for reference.**
Founder gate: G6b (P-4 pgvector; if YES, also read CHANGES.md §P-4 and record the T-006 change in DECISIONS)
Read: ARCH §Governance, MODEL_POLICY Part B
Skills: K9 K11 K16 K21 · review K2 K20 · finish K18  (IDs in SETUP §3)
- [ ] Efficiency Assurance role: weekly metrics from the ledger and events (QA failure rate, repairs, latency, quota use, corrections, escalations).
- [ ] Scheduled meeting (default Sunday 18:00): CEO chairs, Board, QA, EA, directors with items post in `#lessons`; Chief of Staff writes minutes; `lessons` rows; proposals into the approval queue.
- [ ] Meetings page; founder can comment live via chat.
**Acceptance:** a meeting runs from the scheduler with real metrics; at least one lesson is retrieved into a later relevant prompt (test); proposals require founder approval to enact.
**What you'll see:** Sunday-evening minutes and a short list of proposed improvements to approve.

### S12: Skills sourcing and the department/project registration flow `[x]`
Tier T1 · Model `sonnet` · Review `reviewer` (Claude, D-048) · Depends S10
Read: ARCH §Governance §Pipelines
Skills: K9 K11 K16 K19 (supply-chain) K20 (scanner) K22 · review K2 · finish K18  (IDs in SETUP §3)
- [ ] Skills registry page (read-only view of `skills/registry.yaml`: pinned versions, provenance, review status); loading a skill not marked approved is refused. Librarian search is backlog (D-047).
- [ ] Department/project registration flow, in the dashboard: proposal (purpose, roles, sources, schedule, briefing section, budget) → founder approval → role cards → policy → org chart node appears. An approved project is registered but **inactive** until its own build slice (Project backlog) ships its pipeline. No real department is added in this slice (D-038); tests use a fixture department.
- [ ] An approved proposal shows a ready-to-paste build slice for it (from its backlog entry, or drafted from the proposal). The app never edits the build repo; the founder adds the slice to TASKS.md, or asks a Claude session to.
**Acceptance:** an unapproved department cannot run; an unapproved skill cannot be loaded; a fixture department appears on the org chart only after approval, and its registered briefing section appears empty until it has output.
**What you'll see:** an "Add department or project" form; after you approve a proposal, its card appears on the org chart.

**Phase D milestone:** tag `phase-d-done`; Notion milestone page.

---
## Phase E: Hardened and audited

### S13: Hardening, backups, private access `[x]`
Tier **T2** · Model `opus` · Review `reviewer` (Claude, D-048) (D-047 budget) + restore test · Depends S12
Also fixes the serious PRE-EXISTING defects that reviews logged in `plans/post-implementation-checks.md` (D-047).
Founder gate: G7 (answered); G8 (root step, needed only to finish the firewall acceptance; everything else is merged)
Read: ARCH §Security §Recovery, `docs/AUTONOMY.md`
Skills: plan K4 · K17 K19 · review K2 K3 K19 · finish K18 (incl. TDD)  (IDs in SETUP §3)
- [x] Nightly backups to the founder's destination; restore into a clean test stack; retention.
- [x] Port/firewall review (only SSH + Tailscale; review + founder script done, applying it = G8, applied 2026-12-15); secrets audit (git history, logs, DB); log retention; health monitoring with alerts; performance check on the Lenovo under a normal day's load.
- [x] Operator runbook and rollback procedure, demonstrated once.
- [x] (G8 applied 2026-12-15: host nft rule on uid aiorg in `scripts/bootstrap/s13-root-hardening.sh`, founder runs it) (from S09, D-050 residual) Coder sandbox egress: block RFC1918, 100.64/10 (Tailscale), 169.254/16 and the host's addresses from the coder's slirp4netns network (reachable today, S09 review: host SMB 445, LAN ports 8090/5580, dashboard 100.66.205.39:8000). Needs root: on this host AppArmor (`apparmor_restrict_unprivileged_userns=1`) denies CAP_NET_ADMIN in the sandbox namespaces (verified 2026-12-15: nft/`ip link` EPERM via `nsenter --keep-caps` and via `bwrap --cap-add`; nested userns refused). Options: host nft rule matched on a dedicated cgroup for slirp4netns, or an AppArmor profile allowing it.
**Acceptance:** restore succeeds; no public listener besides SSH (or none, if SSH is Tailscale-only); full suite passes on the host; rollback demonstrated.
**What you'll see:** a "System health" page and a weekly backup-OK line in the briefing.

### S14: Final end-to-end audit and report `[x]`
Tier T1 · Model `sonnet`; report cross-checked by `opus` in fresh context · Depends S13
Read: `docs/VALIDATION.md`, `docs/FINAL_REPORT.md`, all `docs/state/slices/*.md` (summaries only)
Skills: K14 · cross-check K2 · finish K18  (IDs in SETUP §3)
- [x] Full scenario: founder request → CEO plan → Board review → director → worker → QA → Chief of Staff report → briefing. Negative tests: approval denied, quota exhausted, provider outage, worker crash, chain-of-command violation. (tests/integration/test_s14_scenario.py; the plan→Director link is finding F1)
- [x] Generate `FINAL_REPORT.md` from evidence; list open issues and risks. (verdict PARTIAL)
**Acceptance:** every mandatory criterion verified or the report says PARTIAL/BLOCKED; numbers trace to ledger rows and test logs.
**What you'll see:** the final report, linked from the dashboard.

---
## Phase F: Post-deploy fixes (live E2E 2026-12-15, D-053)

### S15: Plan steps do real work; chat answers system questions `[x]` (Claude reviewer r1 FAIL -> r2 PASS_WITH_NOTES -> r3 PASS; lows accepted per D-043)
Tier **T2** · Model `opus` · Review `reviewer` (Claude, D-048) (D-047 budget) · Depends S14
Read: `docs/DECISIONS.md` D-053 only; `app/workers/echo.py`, `app/org/chat.py`, `app/ops/health.py`, `app/ops/backup.py` (code, not docs)
Skills: plan K4 · TDD · review K2 K3 · finish K18  (IDs in SETUP §3)
Found by the live E2E after the deploy (2026-12-15). The live stack is deployed at migration 0010; do NOT restart the worker or redeploy (the supervisor deploys after merge).
- [x] **Plan steps do no work.** `app/workers/echo.py:426` makes a real model call only when `task.assignee == "ceo"`; every other role's `work` task (e.g. an approved plan's step for `engineering-director`) "completes" with `{"echo": title}`. Live evidence: task 0e561c51 completed in <1 s with its title as output. Fix: every role with an active role card gets one real model call (`live_reply`, its own role card, the gateway's routing/data-class rules unchanged) for `work` tasks, with the same failure/requeue/stop handling the CEO path has. The reply is text only: no tools, no new task creation, no change to the F1 boundary (a step never starts the Director->coder->QA pipeline). Fake gateway / no gateway keeps the echo. Tests: a non-CEO plan step gets a model reply recorded as `run.output` + `usage.recorded` with that role; provider outage/quota block on a non-CEO step behaves like the CEO path; stop mid-call cancels; data class `founder_private` still never reaches a free tier.
- [x] **Chat can't answer system questions.** The chat snapshot (`app/org/chat.py` `snapshot()`) holds tasks, briefings and events only, so "When was the last backup taken?" has no record to cite. Add citable lines for: last backup (time, ok/failed), last restore test, latest health snapshot (disk free, memory available, worker alive/heartbeat), each with a ref (`backup`/`health` evidence kinds already served by `/api/evidence` if present; else a `stats:`-style key).
- [x] **Garbled grounded reply.** In the claim check (`chat.py` ~line 508) a claim that cites only `stats:*` keys has its text replaced by the stat line, so four such claims rendered "Records found in the last day: 17." four times (live message bead4489). Fix the cause: keep the model's own claim text and check its numbers/timestamps against the cited stats like any other claim (reject -> fallback as today); drop exact-duplicate claims. Keep every existing grounding test passing unchanged (numbers, stamps, quotes and names still must come from the cited records).
- Out of scope (D-053): the plan-risk floor's over-matching (security control; not narrowed), F1 wiring.
**Acceptance:** with the live-style gateway faked, an approved plan's non-CEO step produces a real model reply; chat answers "when was the last backup" from a cited backup record; the bead4489 claim set renders without repeated stat lines; targeted + adversarial tests pass; full suites once before merge.
**What you'll see:** an approved plan's steps show real output on their task pages; the chat can answer backup/health questions.

## Phase G: Headless (evaluation 2026-12-16, D-054, D-055)
Plan and rationale: `docs/state/plans/headless-plan.md` (read only the section your slice names, plus its "Global test and speed rules"). The live stack stays deployed; do NOT restart the worker or redeploy inside a slice unless the slice says so (the supervisor deploys the batch per RUNBOOK §4). Every slice applies the global test and speed rules.

### S16: CLI sign-in watch `[x]` (Claude reviewer r1 FAIL -> r2 PASS_WITH_NOTES; lows accepted per D-043)
Tier **T1** · Model `sonnet` · Review `reviewer` (Claude, D-048) (D-047 budget) · Depends S15
Read: plan §H0; `app/ops/health.py`, `app/ops/tick.py`, `app/org/alerts.py`, `web/src/features/health/HealthPage.tsx` (code, not docs)
Skills: TDD · review K2 · finish K18  (IDs in SETUP §3)
- [x] Health tick checks `claude auth status` and `codex login status` (names and expiry only, never tokens; no secret file reads). An expiry date that can be read (or the first auth failure in the gateway ledger) is stored on the health snapshot.
- [x] Alert 72 h before expiry, and immediately on an auth failure; one alert per state change (no repeats).
- [x] Health page: a "CLI sign-in" card per CLI with days left / OK / FAILED.
**Acceptance:** fake-clock tests for the thresholds and dedup; the parser copes with unknown output (shows "unknown", no crash); Playwright card test.
**What you'll see:** Health > "CLI sign-in" shows days left for Claude and Codex.

### S17: Settings for autonomy, budgets and prompts `[x]`
Tier **T2** · Model `opus` · Review `reviewer` (Claude, D-048) (D-047 budget) · Depends S16
Read: plan §H1; `docs/DECISIONS.md` D-044, D-054, D-055 only; `app/policy/governance.py`, `config/governance.yaml`, `app/org/planning.py`, `app/engineering/pipeline.py`, `app/api/system.py`, `web/src/features/settings/SettingsPage.tsx` (code)
Skills: plan K4 · TDD · review K2 K3 · finish K18
- [ ] `autonomy_level` in `app_settings`: `headless` (default) | `risk_gated` | `approve_all`. Governance reads it (headless: no founder approval and no Board; risk_gated: founder + Board at high risk only; approve_all: today's D-044 behaviour). **Hard floor** (D-055), which always waits for the founder at every level: spend past a hard cap, reading secrets, root steps, deleting production data, sending anything outside under the founder's name. The risk-word floor stays as the high-risk labeller (not narrowed).
- [ ] Budgets in Settings (validated, 422 when out of range): max review rounds (1-3), coder max turns, coder timeout, parallel coders (1-4, default 2), CoS deliberation rounds (1-2, default 1), per-role route override chosen from routes valid in `model_policy.yaml`. The pipeline and the gateway read these at call time.
- [ ] Prompts as data: a versioned `prompts` table (migration) seeded from today's `CODER_PROTOCOL`, `QA_PROTOCOL`, `ANSWER_PROTOCOL` and the CEO/Board/chat/corrections instruction strings. Settings > Prompts shows the current text, history, a diff and reset to default; every save is audited; each ledger row records the prompt version it used; an in-flight run keeps its version. Replace "he" in the corrections prompt with "the founder".
**Acceptance:** governance table test (every level × every risk + each hard-floor item); prompt version pinning test; budget validation tests; Playwright for the three Settings tabs; a headless-mode plan runs with no approval row created.
**What you'll see:** Settings > Autonomy / Budgets / Prompts; tasks show "auto-approved (headless)".

### S18: Activity page and live agent detail `[x]`
Tier **T1** · Model `sonnet` · Review `reviewer` (Claude, D-048) (D-047 budget) · Depends S17
Read: plan §H2; `app/gateway/providers/live.py`, `app/gateway/subproc.py`, `app/workers/echo.py` (`_emit`), `app/api/tasks.py`, `web/src/features/live/*`, `web/src/features/org/*` (code)
Skills: TDD · react-best-practices · review K2 · finish K18
- [ ] The Claude CLI uses `--output-format stream-json --verbose`; Codex parses its existing `--json` stream. Each tool use becomes a `run.step` event: tool, file path or command name (first word + args redacted through `redact.py`), duration, ok/fail. No file contents and no tool output. Batched at most once per second per run.
- [ ] `/activity` page: a live log across all roles, tasks and runs, with filters (role, task, kind, severity) and paging; each line links to its record.
- [ ] Org page: each role shows idle / working (task, current step, elapsed) / waiting with a reason (quota, approval, question, sandbox); running sub-steps (coder, QA, tests) are nested under the role. Task page: a timeline strip per run with durations and tokens.
- [ ] Build runner visibility until S21: the runner script is root-installed, so instead an ops tick reads `/srv/aiorg/artifacts/logs/build-runner.log` start/end lines into a `build_runs` table shown on `/activity`.
**Acceptance:** stream parser tests on recorded fixtures (Claude, Codex, malformed); a test that no file content reaches `run.step`; batching test; Playwright for `/activity` filters + live update and the Org waiting reason.
**What you'll see:** open Activity and watch "coder · Edit app/x.py" / "Bash pytest … 4.1 s ok" as it happens.

### S19: Claude CEO + Codex Chief of Staff deliberation `[x]`
Tier **T2** · Model `opus` · Review `reviewer` (Claude, D-048) (D-047 budget) · Depends S18
Read: plan §H3; `docs/DECISIONS.md` D-054 only; `app/org/planning.py`, `app/policy/governance.py`, `config/model_policy.yaml`, `roles/*.yaml`, `app/org/seed.py`, `app/org/weekly.py`, `web/src/features/tasks/TaskDetailPage.tsx`, `web/src/features/usage/*` (code)
Skills: plan K4 · TDD · review K2 K3 · finish K18
- [x] Routes: `ceo.plan` = `claude_cli:opus, claude_cli:sonnet, anthropic_api:claude-sonnet-5-5` (the API only as overflow, D-055); `chief-of-staff.review` = `codex_cli:default, claude_cli:sonnet` (the fallback is labelled "same-vendor"). Replace S08's pinned-provider check with these. Role cards, seed and Org chart: CEO = Claude Opus; Chief of Staff = Codex (sparring partner + briefings); Board runs only when the autonomy level asks for it (S17).
- [x] Protocol, structured JSON at every step: the CEO drafts (steps, owner role, risk, done-when) → the CoS critiques (at most 5 points `{severity: blocker|major|minor, step, issue, suggestion}`; its prompt is the request + draft only) → the CEO finalises, marking every point accepted/rejected with a one-line reason, and stamps. A stamp missing a point is refused (one retry, then stamp with the point marked "unanswered"). A second round only if a `blocker` was rejected and the budget allows. CoS timeout 120 s; CoS unavailable/quota/unreadable → the CEO stamps alone, marked "not reviewed by CoS"; never blocks.
- [x] Deliberation is stored (draft, critique, final, marks, latency, tokens per call) and shown on a "Deliberation" tab: a step diff, accepted/rejected chips with reasons, and a founder 👍/👎 per point.
- [x] Effectiveness card (Usage page) + a weekly review line: acceptance rate, share of plans changed, added latency p50/p95, Codex calls; downstream comparison (QA first-pass, failed steps, corrections) for CoS-changed vs unchanged plans; 👍 rate. Rule: after 30 or more plans with acceptance under 15% and no outcome difference, the weekly review recommends narrowing or turning off the CoS.
**Acceptance:** fake-provider tests: happy path, CoS timeout, CoS quota, unreadable reply, CEO skips a point, second-round trigger, budget 1 blocks round 2; Codex ledger accounting; metric queries on seeded rows; Playwright for the Deliberation tab and the effectiveness card. Deliberation adds at most 2 model calls per plan by default.
**What you'll see:** every plan shows the CEO–CoS exchange and whether the CoS changed anything; Usage shows if it's worth it.

### S20: Loop-proof engineering pipeline and QA `[x]`
Tier **T2** · Model `opus` · Review `reviewer` (Claude, D-048) (D-047 budget) + sandbox tests · Depends S19
Read: plan §H4 and "Global test and speed rules"; `app/engineering/pipeline.py`, `app/engineering/sandbox.py`, `app/gateway/providers/live.py`, `app/workers/echo.py`, `tests/integration/test_s14_scenario.py` (code)
Skills: plan K4 · TDD · review K2 K3 K19 · finish K18
- [x] Cheap checks first: a sandboxed lint + targeted-test step before any QA model call; red goes back to the coder with the output and no QA call. (lint = `py_compile`; see slices/S20.md)
- [x] QA = `claude_cli:opus` in a fresh context with read-only tools over the clone (Read, Grep, Glob, running the test command, `git diff`/`git log`); route `qa: [claude_cli:opus, claude_cli:sonnet]`; Codex removed from QA (D-054). (no test-running tool: forged-result risk; QA gets the sandboxed test output)
- [x] Round 1 reviews the full diff; later rounds get the listed defects + the repair diff only (verify mode). Defect fingerprint (file + normalised issue): the same fingerprint failing twice → escalate (`failed_qa` + alert), not another round. An unchanged diff between rounds → stop. Defects outside the changed lines → a backlog task, not a fail. Round limit from S17 budgets.
- [x] Warm repair rounds: keep the coder session per task (`--session-id` on round 1, `--resume` on repair, inside the same sandbox clone; session data stays in the task's workspace and is deleted with it).
- [x] F1: an approved plan step owned by an engineering role becomes an `engineering` task (Director → coder → QA). In `approve_all` it waits for the founder like today.
**Acceptance:** scenario tests: a repeated defect escalates; an unchanged diff stops; an out-of-scope defect in round 2 is filed in the backlog and doesn't fail; a QA tool denial is audited; resume uses the same session id (fake CLI); plan step → code task end to end with fakes. Record wall time and model calls of the S14 scenario before/after in the slice record (target 30% fewer calls).
**What you'll see:** approved engineering steps start real coding; QA rounds show "verify" with the defects they check.

### S21: One engine for real repositories `[x]`
Tier **T2** · Model `opus` · Review `reviewer` (Claude, D-048) (D-047 budget) + isolation tests · Depends S20
Read: plan §H5; `docs/DECISIONS.md` D-050, D-055 only; `docs/RUNBOOK.md` §4; `app/engineering/workspace.py`, `app/engineering/sandbox.py`, `app/engineering/pipeline.py`, `scripts/build-runner.sh` (code)
Skills: plan K4 · TDD · review K2 K3 K19 · finish K18
Scope note: keep it the smallest version that works. ai-org is the only repo seeded; outside repos are added by the founder in Settings.
- [x] Repo registry (migration + Settings > Repositories): name, remote URL (SSH, per-repo deploy key path, never a key in the database), default branch, install/lint/test commands, merge mode `pr` (outside repos; never auto-merged) or `local-merge` (ai-org), deploy hook (ai-org only).
- [x] Workspace from a cached bare clone of the chosen repo with a worktree per task (replaces `ensure_toy_repo`; the toy repo stays as the test fixture). Install step: network to package indexes only (PyPI, npm). If that needs a host firewall change, write the exact root command to the slice record and exit `NEEDS_FOUNDER S21 root step`. Coding stays offline in bubblewrap.
- [x] The coder gets the repo's `CLAUDE.md` via `--append-system-prompt` (still `--setting-sources ""`: no hooks or permissions loaded). Parallel tasks capped by the S17 budget.
- [x] Result: `pr` → push the branch with the deploy key and open a PR (`gh`); `local-merge` → merge to main after QA pass. ai-org auto-deploy (D-055): only when no task is running; backup → rehearsal → deploy → health check → automatic rollback on failure; the founder can turn it off in Settings.
- [x] Importer: `aiorgctl import-slices` turns `[ ]` slices in `docs/TASKS.md` into engineering tasks for ai-org (dependencies kept). Once one imported slice has run end to end in the org, the slice record gives the founder the root step to disable `build-runner.service` (NEEDS_FOUNDER is not needed for that; it's a follow-up).
**Acceptance:** isolation tests (no other task's branch reachable; deploy key readable only by the push step); install-step network allowlist test; a PR against a local bare "remote" fixture; the importer on today's TASKS.md; auto-deploy rollback on a forced failing health check (rehearsal env); one live smoke test on a throwaway repo, marked live.
**What you'll see:** Tasks > New > pick a repository; the run ends with a PR link or a merged commit (ai-org deploys itself and shows it on Health).

### S22: Context engineering `[x]`
Tier **T1** · Model `sonnet` · Review `reviewer` (Claude, D-048) (D-047 budget) · Depends S21
Read: plan §H6; `app/gateway/assemble.py`, `app/gateway/providers/live.py`, `app/gateway/ledger.py`, `app/engineering/pipeline.py`, `CLAUDE.md`, `docs/DECISIONS.md` headers only (code)
Skills: TDD · review K2 · finish K18
- [x] Prompt caching on `anthropic_api`: `cache_control` at the end of the constitution/role_card/policy prefix; cache read/write tokens in the ledger.
- [x] Repo context pack: the repo's `CLAUDE.md` + a generated map (at most 2k tokens: modules, entry points, test layout) + lessons (at most 20 lines); rebuilt only when the default branch moves; given to the coder and QA.
- [x] Lessons: QA defect fingerprints seen 3 or more times become lesson suggestions; added automatically in headless mode, otherwise listed for approval.
- [x] Ledger logs prompt tokens per part kind; the estimator is tuned against real counts; a "Context" card on Usage shows average prompt size per role, cache hit rate and the top contributors.
- [x] Trim `CLAUDE.md` to standing rules only (move D-042 and history notes into DECISIONS references). Do not change any rule's meaning.
**Acceptance:** byte-stable cache prefix snapshot test; ledger cache-token test; map size test; lessons limit + dedup test; Playwright for the Context card. Record the repair-round prompt size vs round 1 (target 40% smaller).
**What you'll see:** Usage > Context shows prompt sizes and cache hit rate per role.

### S23: Headless operations `[x]`
Tier **T1** · Model `sonnet` · Review `reviewer` (Claude, D-048) (D-047 budget) · Depends S22
Read: plan §H7; `app/ops/tick.py`, `app/org/briefing.py`, `app/org/notify.py`, `app/ops/backup.py` (code)
Skills: TDD · review K2 · finish K18
- [x] Watchdog: a running task with no event for 2× its timeout → requeue once, then dead-letter + alert; shown on `/activity`.
- [x] Daily digest (dashboard + Notion/ntfy when configured): done, failed, waiting on the founder (hard-floor items), spend, CoS effectiveness, sign-in days left.
- [x] Nightly `git push origin main --tags` from the ops tick (existing SSH key; failure → alert, no retry storm).
**Acceptance:** watchdog fake-clock tests; digest content from seeded rows; push step tested against a local bare remote.
**What you'll see:** a daily digest in Briefings; stuck tasks flagged on Activity.

### S24: Org chart motion and conversations `[x]`
Tier **T1** · Model `opus` (supervisor session, founder request 2026-12-16) · Review `reviewer` (Claude, D-048) (D-047 budget) · Depends S23
Read: `web/src/features/org/*`, `web/src/features/live/useLiveEvents.ts`, `app/api/messages.py` (code)
Skills: official GSAP skills (`gsap-core`, `gsap-react`, `gsap-timeline`, `gsap-performance`, MIT, installed to `~/.claude/skills`)
- [x] Modern cards: role icon, department, full names, status pill; a working role gets a running border glow and live timer.
- [x] Activity sparks: model call, tool step, new task, started, done, briefing → GSAP ripple + floating word on that role's card.
- [x] Requests travel as a red dot along the line (sender → recipient, replies back); line colour says message / task handoff / escalation; legend.
- [x] Conversation bubble on the pair's line (latest line + count), expanding into the thread; `GET /api/messages/thread` (session, redacted, secret tasks hidden, ≤30).
- [x] Header counts (working / waiting / idle) tween on change; live feed slides new events in; GSAP entrance; reduced motion respected.
**Acceptance:** unit tests for sparks, handoffs, conversation edges; pytest for the thread endpoint (auth, both ways, redaction, secret, cap); Playwright S24 (desktop + phone, axe).
**What you'll see:** an animated org chart where requests move as red dots and each conversation opens from a chat bubble.

### S25: Role visibility to the T `[x]`
Tier **T1** · Model `opus` (supervisor session, founder request 2026-12-17) · Review `reviewer` (Claude, D-048) (D-047 budget) · Depends S24
Read: `web/src/features/org/*`, `app/api/roles.py`, `app/api/activity.py`, `app/api/messages.py`, `web/src/features/tasks/DeliberationTab.tsx` (code)
- [x] A card opens the role's workspace: live state on top; tabs Work (recent tasks + outputs), Plans / Feedback / Verdicts (CEO, Chief of Staff, Board: each plan, its steps, the CoS point counts, the full CEO ↔ CoS exchange), Files (files created/edited, code changes with +/− and a coloured diff), Messages, Log, About (the role card). `GET /api/roles/{slug}/workspace` (session, redacted, secret tasks and dangling links hidden).
- [x] A collapsible transaction log under the chart (and per role in its panel): every event, newest first, paged; a row opens to all its fields and payload. The Activity role filter also matches steps a role ran on another role's task.
- [x] The chat bubble no longer pulses: one stable edge per pair, bubbles drawn in their own layer keyed by pair, pop-in once per pair, hover changes colour only.
**Acceptance:** pytest for the workspace endpoint (auth, 404, plans per role + CoS counts, secret plan, files created/edited/failed/secret/other role, code changes counts + redaction + secret, outputs, messages, dangling link, activity filter); unit tests for the stable peer edge; Playwright S25 (desktop + phone, axe) incl. a bubble re-mount probe.
**What you'll see:** click the CEO for its plans and the Chief of Staff's feedback; click any role for its files, diffs, messages and log; open the transaction log under the chart.

---
## Build runner (`scripts/build-runner.sh`, written in S00)
Loop: read `docs/TASKS.md` → next `[ ]` slice whose dependencies are `[x]` → parse its header for the model; effort is that model's default in MODEL_POLICY Part A (haiku low, sonnet high, opus high) → in a scrubbed environment (`env -i` with only `HOME PATH USER LOGNAME LANG TERM XDG_RUNTIME_DIR DOCKER_HOST`; the runner's own `NOTION_*`/`NTFY_*` never pass through) first run `scripts/check-env-clean.sh`; if it isn't `ENV_CLEAN`, don't launch, mark the slice `[!]` "key variables in session env" and alert → run
`claude -p "Run slice <ID> per CLAUDE.md." --model <model> --effort <effort> --permission-mode acceptEdits --output-format json` in the repo, with `.claude/settings.json` allowlists in force → read the final status line:
- `SLICE_DONE` → verify the marker is `[x]` and the slice record exists → next slice. At a phase tag, post to the Notion inbox.
- `CONTINUE` → start a fresh session on the same slice (context cleared). Max 4 continuations per slice, then `[!]`.
- `BLOCKED` / `NEEDS_FOUNDER` → Notion inbox item with the reason (via `aiorg-notify`; mentions the founder if `NOTION_FOUNDER_USER_ID` is set in `notify.env`), skip to the next independent slice if any, else exit 0 (stopped, waiting on you; systemd does not restart it). A `NEEDS_FOUNDER` block lifts itself on the next start once that gate's `Answer` line in `docs/state/FOUNDER_GATES.md` has changed on `main`; other blocks lift when you delete the slice's line in `/srv/aiorg/artifacts/runner/blocked`. Then `sudo systemctl start build-runner`.
- Usage-limit or rate-limit error (5-hour or weekly window) → the session has already checkpointed (CLAUDE.md asks for small commits, and an interrupted session's work stays on the slice branch); the runner records the reset time from the error message, or probes with a tiny `claude -p --model haiku "ok"` every 20 minutes if no time is given, sleeps until then, and resumes the **same** slice in a fresh session that starts from `HANDOFF.md` and the branch. Not counted as a failure and doesn't use a continuation. A pause expected to last more than 6 hours (weekly limit) posts a Notion inbox item with the expected resume time.
- A usage-window pause is recognized only from a failed session (error flag or nonzero exit) whose error names the limit; words like "rate limit" in a normal result don't count. More than 20 pauses on one slice → blocked. A session over 4 hours is stopped and counted as a continuation.
- Any other error → one retry, then blocked.
- On start (including after a reboot), a slice already `[~]` is resumed first, in a fresh session from `HANDOFF.md` and its branch (not counted as a continuation).
- Notion posts before S05 (which adds the inbox properties) are title + body only; if Notion fails, log to `/srv/aiorg/artifacts/logs/build-runner.log` and keep going.

Slice state lives in git (`TASKS.md` markers on `main`, set by the slice sessions) and `HANDOFF.md`; the runner never edits git. Its own bookkeeping is two small files outside git in `/srv/aiorg/artifacts/runner/`: `active` (current slice, continuation/retry/pause counters) and `blocked` (runner-side blocks with reason). A reboot just restarts the loop (the unit is enabled at boot) and resumes `active`, or else any `[~]` slice, before new ones. Human-watched slices (S00, S01) are never started unattended. One runner at a time (lock file). Keys (D-036, D-039): the runner holds none. Its unit loads no `EnvironmentFile`; it starts every session with `env -i` and checks that exact environment with the root-owned copy of `check-env-clean.sh`. Notices are written as small JSON files to `/srv/aiorg/notify-spool/`; the separate `aiorg-notify` service (own user, hardened, holds `notify.env`) posts them to the Notion inbox, parks failures for a 15-minute retry, and quarantines anything malformed. Runner output goes to the journal (`journalctl -u build-runner`) plus its own log written as `aiorg`; nothing running as root writes inside a folder `aiorg` can modify. A `NEEDS_FOUNDER` block lifts when the named gate's `Answer` line changes on `main`. Install/update: the founder runs `sudo bash scripts/ops/install-runner.sh` **from his own checkout** (never from `/home/aiorg/ai-org`; the script refuses paths the build user could write), after reviewing the commit. Quarantined notices are in `/var/lib/aiorg-notify/{bad,dead}`. Tests: `tests/runner/test_build_runner.sh`, `tests/runner/test_notify_drain.sh`. The runner never edits code itself and never changes models outside the slice header; in-slice escalation (MODEL_POLICY §Escalation rules) happens inside the session through subagent model overrides and is recorded in the slice record.
---
## Project backlog (not built until the founder adds them; D-038)
The organization is built first (S00 to S14 without S06). Each project below is added later: you approve it in the S12 flow, then its build slice is added to the queue. Until then these are notes, not work: the runner never starts them.

### P1: AI and agentic-AI news (AI Research department) `[-]`
From the original S05: source allowlist, fetch, dedup, triage (Haiku API, free tiers as fallback), Sonnet summary of the top items, all with source links; a "News" briefing section; deterministic QA (every item has a resolving URL, no duplicates, dates within window). Read when added: ARCH §Pipelines.

### P2: Career intelligence (Career Intelligence department) `[-]`
Tier T1 · Model `sonnet` · Review `reviewer` (Claude, D-048) · Depends S12 (registered through the department/project flow)
Founder gate: G4 (career targets) and G5 (P-3; if YES, also read CHANGES.md §P-3 and add the email-alert ingest)
Read: ARCH §Pipelines §Memory §Gateway, SETUP §Career targets
Skills: K9 K11 K14 K15 K16 · review K2 K20 · finish K18  (IDs in SETUP §3)
- [ ] Target list (companies, roles, locations, seniority) from SETUP; official public job-board feeds/APIs only; `jobs_seen` dedup.
- [ ] Public-data parsing on free tier; matching against profile on Claude only; ranked matches with why-it-fits and a link.
- [ ] Networking targets from public sources, with a drafted (not sent) intro note.
- [ ] Briefing sections + Jobs page (save / dismiss; dismissals feed matching).
**Acceptance:** fixture-based tests for parsing and dedup; live run returns ≥1 real posting from a target company or a clear "none found" with sources checked; nothing is submitted or sent anywhere.
**What you'll see:** "Jobs for you" and "People to meet" in the briefing.

### P3: Consulting Intelligence `[-]`
From the original S12: a department with a founder-approved source list; leads go into a "Consulting leads" briefing section.
