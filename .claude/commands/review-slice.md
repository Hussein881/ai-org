---
description: Independent end-of-slice review and testing by the Claude `reviewer` subagent (opus, fresh context). Codex is not used (D-048). Max 3 rounds (D-047).
---
Round 1 (full review):
1. Write `artifacts/review/<slice>-input.md` containing only: the slice section from docs/TASKS.md, the test output summary (counts, not logs), and the list of changed files.
2. Launch the `reviewer` subagent (Agent tool, `subagent_type: reviewer`) with: "Round 1 full review of branch <branch> vs main. Input: artifacts/review/<slice>-input.md." Save its output to `artifacts/review/<slice>-review<N>.txt`.

Rounds 2 and 3 (verify rounds):
3. Write `artifacts/review/<slice>-input<N>.md`: the previous round's defect list and the commit range of the repair.
4. Launch the `reviewer` subagent with: "Verify round <N>. Input: artifacts/review/<slice>-input<N>.md. Review only the repair range <range>."

Always:
5. Never give the reviewer your conversation, your reasoning or your opinion of the defects: only the input file.
6. **Repair by class, not by example:** for each defect find every sibling of its class and prefer a change that removes the class (one shared helper at the boundary, deny by default). Add one test per class and check it fails on the old code. Run only the tests for the changed files plus the class tests (D-047).
7. PRE-EXISTING defects never block the slice: add them to `plans/post-implementation-checks.md` (serious ones also as a `[ ]` line under S13 in docs/TASKS.md).
8. After round 3, apply D-043. Record each verdict and the reviewer identity ("Claude Opus 5.5, fresh-context subagent") in the slice record. Do not argue with the verdict in the record.
