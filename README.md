# AI Org (private)
A self-hosted "AI organization" on the Lenovo: a CEO, Board Advisor, Chief of Staff, Engineering Director, coding workers and QA, run by AI models, with the founder in charge through a dashboard. Built slice by slice by Claude Code (S00 to S15) and running live since 2026-12-16.

## Use it
- Dashboard: http://100.66.205.39:8000 over Tailscale; log in with the founder email. Laptop tunnel and password reset: `docs/RUNBOOK.md`.
- Send work: Tasks -> New, assigned to the CEO (plan, Board review, your approval, steps answered by each role) or to the Engineering Director (real code, written in a sandbox and checked by QA).
- Status: `docs/FINAL_REPORT.md` (also the "Final report" page in the dashboard). Current state: `docs/state/HANDOFF.md`.

## Operate it
- Start, stop, backups, restore, deploy, rollback, firewall: `docs/RUNBOOK.md`.
- Emergency stop: the dashboard button, or `scripts/aiorgctl stop --reason "..."`. Credential revocation: `docs/SETUP.md` §6.

## Change it
New work is added as a slice in `docs/TASKS.md` and run by `build-runner.service` under the rules in `CLAUDE.md`; a merged slice goes live only through the deploy in `docs/RUNBOOK.md` §4. The original design package is in `docs/` (start with `docs/README.md`).
