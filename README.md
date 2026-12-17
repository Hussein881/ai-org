# AI Org
A self-hosted "AI organization": a CEO, Board Advisor, Chief of Staff, Engineering Director, coding workers and QA, run by AI models (Claude Code, optionally Codex) on your own Ubuntu server, with you in charge through a live dashboard. Built slice by slice by Claude Code (S00 to S25).

## Install
```bash
git clone https://github.com/Hussein881/ai-org.git && cd ai-org
sudo bash scripts/install.sh
```
Needs Ubuntu 24.04+ with systemd, 4 GB+ memory and a Claude subscription. Everything else is optional. Full guide (requirements, what the script automates, the steps left to you, Tailscale, keys, updating, uninstalling): **`docs/INSTALL.md`**.

## Use it
- Send work: Tasks → New, assigned to the CEO (plan, Chief of Staff challenge, Board review, your approval, steps answered by each role) or to the Engineering Director (real code, written in a sandbox and checked by QA).
- Watch: the org chart shows requests moving between roles. Click a role for its work, plans, feedback, files, messages and log.
- Status of the build: `docs/FINAL_REPORT.md` (also the "Final report" page in the dashboard).

## Operate it
- Start, stop, backups, restore, deploy, rollback, firewall: `docs/RUNBOOK.md`.
- Emergency stop: the dashboard button, or `scripts/aiorgctl stop --reason "..."`.

## Change it
New work is added as a slice in `docs/TASKS.md` and built by Claude Code under the rules in `CLAUDE.md` (by hand, or hands-free with `build-runner.service`); a merged slice goes live only through the deploy in `docs/RUNBOOK.md` §4. The original design package is in `docs/` (start with `docs/README.md`).
