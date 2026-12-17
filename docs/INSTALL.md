# Installing AI Org

AI Org is a self-hosted "AI organization": a CEO, Chief of Staff, Board Advisor, Engineering Director,
coding workers and QA, run by AI models on your own Linux server, with you in charge through a web
dashboard. This guide takes you from a fresh server to a running org. Most of it is one script.

## 1. What you need

| | Needed? | What for |
|---|---|---|
| **Ubuntu server** 24.04 or newer, with systemd, x86_64 or arm64, 4 GB+ memory (8 GB is comfortable), 20 GB+ free disk | yes | everything runs here. A spare PC, a mini PC or a cloud VM works. Not inside a container or WSL1 |
| An admin user with `sudo` on it | yes | only the install itself uses root |
| **Claude subscription** (Pro or Max) | yes | every role runs on Claude Code, signed in with your subscription. Max is recommended: the org makes many calls a day |
| ChatGPT account (for **Codex**) | optional | the Chief of Staff challenges the CEO's plans with a second model. Without it, that role falls back to Claude and the dashboard marks it "same vendor" |
| Anthropic API key | optional, **paid** | with a key set, some roles use it routinely (Engineering Director, Chief of Staff chat, news scout), and QA summaries switch to it once Claude usage passes 70% (`config/model_policy.yaml`). Set a monthly spend limit in the Anthropic Console before adding it. Leave it out to run on the subscription alone |
| Gemini / OpenRouter keys | optional | free models for public research (news scout) |
| Tailscale | optional, recommended | opens the dashboard from your phone and laptop without exposing it to the internet |
| Notion integration, ntfy | optional | inbox and push alerts. The dashboard shows everything without them |

## 2. Install (about 15 minutes, mostly waiting)

On the server, as your admin user:

```bash
git clone https://github.com/Hussein881/ai-org.git
cd ai-org
sudo bash scripts/install.sh --check    # preflight only: changes nothing
sudo bash scripts/install.sh
```

The installer asks three things: your dashboard **email**, a **password** (12+ characters), and,
near the end, it starts the **Claude Code** and **Codex** sign-ins. Each sign-in prints a link: open
it on any device, approve, and paste the code back. Press Ctrl-C at the Codex step to skip it.

When it finishes it prints the dashboard address. Open it and log in.

### What the script does for you
1. Checks the machine. 2. Installs git, bubblewrap (the coder sandbox), Node.js LTS, Docker Engine
with rootless mode and Compose (a Docker it installs fresh has its root daemon turned off), and, on Ubuntu, the AppArmor profiles that bubblewrap and rootless
Docker need. 3. Creates the service user `aiorg` (no password, no general sudo). 4. Creates
`/srv/aiorg` (workspaces, backups, logs) and empty key files in `/srv/aiorg/secrets` (root only).
5. Puts the code at `/home/aiorg/ai-org`. 6. Installs uv with Python 3.12, Claude Code and the Codex
CLI for `aiorg`, and starts rootless Docker for it. 7. Writes `.env` (random database password and
session secret, your login), builds the dashboard image and starts Postgres and the dashboard. 8.
Installs and starts `aiorg-worker.service`, plus a sudo rule that lets `aiorg` only start, stop
and restart its own services. 9. Signs in the CLIs. 10. Checks that everything answers.

It never stores or prints an API key, never changes SSH or firewall settings, and never logs in to
Tailscale for you. Running it again is safe: it keeps your database, password and keys.

### Options
| Option | Effect |
|---|---|
| `--email you@example.com` | login email without asking |
| `--password-file FILE` | password from a file (first line). With no terminal and no file, a random one is saved to `/home/aiorg/ai-org/var/initial-password` |
| `--bind-ip IP`, `--port N` | where the dashboard listens. Default: the Tailscale address if Tailscale is up, else `127.0.0.1`; port 8000 |
| `--with-tailscale` | also install the Tailscale package |
| `--skip-login` | skip the CLI sign-ins (do them later, section 4) |
| `--git-push` | keep the worker's nightly `git push origin main` (off by default) |
| `--refresh` | replace an existing `/home/aiorg/ai-org` with this copy; the old one is moved aside and its `.env` kept |
| `--yes` | don't ask before changing the machine |

## 3. Reaching the dashboard

- **With Tailscale** (recommended): `sudo tailscale up` on the server, approve it, install Tailscale on
  your phone and laptop, then re-run `sudo bash scripts/install.sh` so the dashboard listens on the
  Tailscale address. Open `http://<tailscale-ip>:8000`.
- **Without Tailscale** the dashboard listens on `127.0.0.1` only. From your laptop:
  `ssh -N -L 8000:127.0.0.1:8000 <you>@<server>` and open http://localhost:8000.

The dashboard is plain HTTP on purpose. Don't publish its port to the internet.

## 4. After the install (your part, about 20 minutes)

1. **Tell the org who you are.** Edit `/home/aiorg/ai-org/constitution/founder.md`: who you are, what
   you're building, your principles and standards. Every agent reads it on every call, so be specific.
   The file in the repository is the original founder's: rewrite it. Then `sudo systemctl restart aiorg-worker`.
2. **Keys (optional):** `sudo nano /srv/aiorg/secrets/providers.env` and `.../notify.env`, then
   `sudo systemctl restart aiorg-worker` and `sudo systemctl start aiorg-keycheck`. The result (PASS or
   FAIL per provider, never the key) is in `/srv/aiorg/artifacts/keycheck.txt`.
3. **Sign-ins, if you skipped them:**
   ```bash
   sudo -iu aiorg claude auth login            # Claude subscription
   sudo -iu aiorg codex login --device-auth    # ChatGPT, optional
   sudo systemctl restart aiorg-worker
   ```
   Claude Code sign-ins expire from time to time. When model calls start failing, run the first line again.
   Never put `ANTHROPIC_API_KEY` in `aiorg`'s shell: Claude Code would bill the API instead of your subscription.
4. **Hardening (recommended on a home network):** read, then run, `sudo bash /home/aiorg/ai-org/scripts/bootstrap/s13-root-hardening.sh`.
   Without arguments it only prints the rules. `--apply` stops the org's processes from reaching your LAN, and
   `--apply --inbound` adds an inbound firewall (SSH and Tailscale only).
5. **Backups** run nightly into `/srv/aiorg/backups` on the same disk. Copy that folder off the machine
   yourself (see `docs/RUNBOOK.md` §3).

## 5. Using it

- **Send work:** in the dashboard, Tasks → New, assigned to the **CEO**. The CEO plans it, the Chief of Staff
  challenges the plan, the Board reviews it, then you approve it (or, in fully headless mode in Settings, the
  org goes ahead without you). Assign it to the **Engineering Director** for code: written in a sandbox and checked by QA.
- **Watch:** the org chart shows requests moving between roles. Click a role for its work, plans, feedback,
  files, code changes, messages and full log.
- **Stop everything:** the Emergency stop button, or `sudo -iu aiorg /home/aiorg/ai-org/scripts/aiorgctl stop --reason "..."`.
- Day-to-day operations (restart, backups, restore, updates, rollback): `docs/RUNBOOK.md`.

Known limit: coding tasks can only install Python packages today. A JavaScript app needs its npm packages
installed by hand in its workspace, or it will fail QA.

## 6. Developing AI Org itself with Claude Code (optional)

The org was built slice by slice by Claude Code under the rules in `CLAUDE.md`. To keep developing it:

- Work as `aiorg` in a **separate git worktree**, never in `/home/aiorg/ai-org`: the live worker runs from that folder.
- Interactive: `sudo -iu aiorg`, then `cd ~/ai-org && claude`. Claude Code reads `CLAUDE.md`, which defines
  the tiers, tests and review rules. Add new work as a slice in `docs/TASKS.md`.
- Hands-free: `build-runner.service` (installed, not enabled) works through the open slices in `docs/TASKS.md`
  by itself: `sudo systemctl start build-runner`. Read `scripts/build-runner.sh` first.
- Deploying a change: `docs/RUNBOOK.md` §4 (backup, rehearsal, swap the image, restart the worker).
- Codex is used only as the Chief of Staff's voice inside the org, not for building or reviewing the code.

## 7. Updating

```bash
sudo -iu aiorg
cd ~/ai-org && git pull --ff-only
```
Then follow the deploy steps in `docs/RUNBOOK.md` §4. They rebuild the image, migrate the database after a
backup, and restart the worker.

## 8. Troubleshooting

| Symptom | Fix |
|---|---|
| `rootless Docker does not answer` | Log in as `aiorg` once over SSH (`ssh aiorg@server` needs your key in `/home/aiorg/.ssh/authorized_keys`), or check `sudo -u aiorg XDG_RUNTIME_DIR=/run/user/$(id -u aiorg) systemctl --user status docker`. On Ubuntu, `/etc/apparmor.d/` needs a profile for `/usr/bin/rootlesskit` (the installer writes one when it's missing) |
| `bubblewrap cannot create a sandbox` | the same AppArmor profile for `/usr/bin/bwrap`. Coding tasks refuse to run unsandboxed |
| Dashboard not healthy | `sudo -iu aiorg docker compose -f ~/ai-org/docker-compose.yml logs api` |
| Worker errors | `/srv/aiorg/artifacts/logs/aiorg-worker.log` |
| Model calls fail | `sudo -iu aiorg claude auth status`; sign in again (section 4) |
| Forgot the password | `sudo -iu aiorg`, `cd ~/ai-org && uv run python -m app.cli set-password`, then `docker compose up -d` |

## 9. Uninstalling

```bash
sudo systemctl disable --now aiorg-worker build-runner
sudo -iu aiorg bash -c 'cd ~/ai-org && docker compose down -v'   # -v deletes the database
sudo rm -f /etc/systemd/system/{aiorg-worker,aiorg-keycheck,build-runner}.service /etc/sudoers.d/aiorg
sudo rm -rf /usr/local/lib/aiorg
grep -l "AI Org installer" /etc/apparmor.d/* 2>/dev/null | xargs -r sudo rm -f   # profiles the installer wrote
sudo systemctl reload apparmor        # already-loaded profiles go away at the next reboot
sudo loginctl disable-linger aiorg && sudo deluser --remove-home aiorg
sudo rm -rf /srv/aiorg       # backups and keys too: copy anything you want first
```
Then sign the CLIs out of their accounts (claude.ai and ChatGPT settings) and revoke any API keys you added.
