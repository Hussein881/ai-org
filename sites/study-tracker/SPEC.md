# Study tracker: spec and data model (v1)

A local, single-user web page to track study topics, log study sessions and see what to revisit next.
Core workflow: pick a topic, study it, log the session, update its status, check what is next.

## User stories

| ID | As the user, I can... | Accepted when |
|---|---|---|
| U1 | see all four streams on Overview | each shows progress % or the empty state; the streak and the revisit-next list are shown |
| U2 | open a stream | its non-archived topics show title, status and last reviewed date (or "never") |
| U3 | add and edit a topic | title, status, notes and resource links are saved and survive a reload |
| U4 | set a topic's status | progress and revisit next update at once |
| U5 | archive and unarchive a topic | an archived topic leaves progress and revisit next; its sessions stay |
| U6 | log a session, including a past day | a future date or minutes outside 1-1440 is rejected with a message |
| U7 | read the session log | sessions are listed newest day first, with topic, stream, minutes and note |
| U8 | export and import my data | an export imported into an empty browser restores topics, sessions and theme |
| U9 | choose a theme | light, dark or system; the choice survives a reload |

## Views

- **Overview** (U1): stream progress, streak, revisit next.
- **Stream detail** (U2-U5): the stream's topics, with a toggle to show archived ones.
- **Session log** (U6, U7): the log and the "log session" form. The form can also be opened from a topic.
- **Settings** (U8, U9): export/import, theme.

Every view has a loading, empty and error state, works by keyboard and fits a phone screen.

## Data model

### Stream (fixed, in code)

| id | name | Starter topics |
|---|---|---|
| `cpu-architecture` | CPU Architecture | cache hierarchy, pipelining, branch prediction |
| `debugging` | Debugging | gdb, core dumps, race conditions |
| `c-programming` | C Programming | pointers, memory management, undefined behavior |
| `ibm-experience` | IBM Experience | STAR stories for IBM projects |

There is no add, rename or delete of streams in v1.

### Topic

| Field | Type | Rule |
|---|---|---|
| `id` | string (UUID) | unique, never reused |
| `streamId` | string | one of the four stream ids |
| `title` | string | not empty after trimming |
| `status` | `not_started` \| `in_progress` \| `confident` | default `not_started`; the only measure of progress |
| `notes` | string | may be empty |
| `links` | list of `{label, url}` | resource links; `url` must be `http` or `https` |
| `archived` | boolean | default `false` |
| `createdAt` | string | ISO 8601 UTC timestamp |

### StudySession

| Field | Type | Rule |
|---|---|---|
| `id` | string (UUID) | unique |
| `topicId` | string | an existing topic; new sessions only on non-archived topics |
| `date` | string `YYYY-MM-DD` | local calendar day; past allowed, later than today rejected |
| `minutes` | integer | 1-1440 |
| `note` | string | may be empty |

### Stored document

```json
{ "version": 1, "topics": [], "sessions": [], "settings": { "theme": "system" } }
```

`lastReviewed`, progress, revisit next and streak are derived, never stored.

## Rules

`date` values are calendar days. Day differences count calendar days, not 24-hour blocks, so daylight
saving changes nothing. "Today" is the current day in the browser's local timezone. A stored `date` never
changes when the timezone does.

- **Progress %** per stream = confident non-archived topics / non-archived topics, rounded down, so 100%
  means all are confident. A stream with no non-archived topics shows the empty state, not 0%.
- **lastReviewed** = the latest session `date` for the topic, or none. A backdated session never moves it
  backwards.
- **Revisit next** (non-archived topics only):
  - status not `confident`: never reviewed, or `today - lastReviewed > 7` days;
  - status `confident`: `today - lastReviewed > 30` days, or never reviewed.
- **Revisit order**: never reviewed first, then oldest `lastReviewed`; ties by `createdAt`, then `id`.
- **Streak** = consecutive local days with at least one session, ending today, or ending yesterday if today
  has none. Otherwise 0. Several sessions on one day count once. Sessions of archived topics count.

### Examples (today = 2026-03-20)

| Case | Result |
|---|---|
| `in_progress`, last reviewed 2026-03-13 (7 days) | not in revisit next |
| `in_progress`, last reviewed 2026-03-12 (8 days) | in revisit next |
| `confident`, last reviewed 2026-02-18 (30 days) | not in revisit next |
| `confident`, last reviewed 2026-02-17 (31 days) | in revisit next |
| sessions on 03-18 and 03-19, none on 03-20 | streak 2 |
| latest session on 03-18 | streak 0 |
| 1 of 3 topics confident | 33% |

## Seeding, export and import

- The starter topics are created only when no stored data exists. They are ordinary topics: edit or archive them.
- Export downloads the stored document as JSON.
- Import **replaces** all data, after a confirmation that says so. The whole file is validated against the
  rules above first; if anything is invalid, nothing changes. An imported file is untrusted: text is shown
  as plain text, and non-`http(s)` links are rejected.
- Data that cannot be read or saved shows an error; it is never silently replaced by the seed.

## Decisions made while writing this

| Decision | Reason |
|---|---|
| Data stays in the browser (`localStorage`); no server, no accounts | single user, local page; export/import is the backup |
| Stream list lives in code, not in the stored document | streams are fixed in v1 |
| Import replaces instead of merging | no conflict rules to get wrong |
| Sessions cannot be edited or deleted in v1 | not part of the requested workflow |
| Stack: React, TypeScript strict, shadcn/ui | the founder's front-end default |

## Deferred (not in v1)

- Configurable streams (add, rename, delete).
- Advanced filtering.
- Reset (wipe or re-seed data).

## Models for building this app

These are the picks for the build, following `docs/MODEL_POLICY.md`; they are not a record of runs.

| Step | Model (route) | Reason |
|---|---|---|
| Planning | Claude Opus 5.5 (`claude_cli opus`) | capable: design mistakes are the costly ones |
| Coding | Claude Sonnet 5.5 (`claude_cli sonnet`) | best value for coding; escalate to Opus after failure |
| Review | Codex, ChatGPT plan default (`codex_cli`, read-only) | capable, and a different vendor from the coder |
| Routine (search, running tests, summaries) | Claude Haiku 5.5 (`claude_cli haiku`) | cheap and enough for the job |

If Codex cannot be used for review, say so in the delivery report. A Claude reviewer in fresh context is then
a fallback, and it does not meet the different-vendor rule.
