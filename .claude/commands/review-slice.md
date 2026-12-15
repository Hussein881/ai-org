---
description: Independent end-of-slice review (Codex read-only, falls back to the reviewer subagent)
---
1. Write `artifacts/review/<slice>-input.md` containing only: the slice section from docs/TASKS.md, the test output summary, and the list of changed files. (For T2 plan review, include the written plan instead of the diff.)
2. Run Codex non-interactively, read-only, in the repo, e.g.:
   `codex exec --sandbox read-only "Review the changes on this branch vs main against artifacts/review/<slice>-input.md. Classify each defect SERIOUS (wrong data saved/changed, security/secrets/auth/sandbox weakness, spending money, sending on the founder's behalf, failing test, broken acceptance criterion) or LOW. For each defect name its general class (e.g. any spelling of a security control, any encoding of a secret, any code path that writes this field) and list other places in the diff with the same class. Verdict PASS, PASS_WITH_NOTES or FAIL; list defects as path:line — severity — class — problem — evidence; max 20 lines." < /dev/null`
   (S00 confirms the exact flags with `codex exec --help` and records them here.)
3. If Codex fails to run or its usage window is exhausted, use the `reviewer` subagent instead and mark the review same-vendor.
4. **Repair by class, not by example** (before asking for another review): for each defect, find every sibling case of
   its class (grep the pattern; check every code path that writes the same field and every gate on the same decision),
   not just the line Codex quoted. Prefer a change that removes the class (deny by default, validate once at the
   boundary, one shared helper) over extending a list of cases. Add one test per class that would have caught the
   siblings. Record each class and the siblings checked in the slice record. A repair that only patches the quoted
   example counts as unfinished.
5. Record the verdict, reviewer identity and model ID in the slice record. Do not argue with the verdict in the record; fix the defects or mark them as residual risk with a reason.
