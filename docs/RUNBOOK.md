# RUNBOOK: operating the AI Organization on the Lenovo (S13)
Commands run on the server as `aiorg` from `~/ai-org`, over SSH (`ssh aiorg@100.66.205.39`). Root commands are marked `sudo`.
Dashboard: http://100.66.205.39:8000 (Tailscale only; log in with the founder email). From a laptop without Tailscale:
`ssh -N -L 18000:100.66.205.39:8000 <your-own-user>@<server>` then http://localhost:18000. Not as `aiorg`: the §6
egress guard refuses connections from `aiorg` to the server's own addresses. Reset the dashboard password (as `aiorg`,
in a real terminal): `uv run python -m app.cli set-password`, then `docker compose up -d`. "System health" in the nav shows disk, memory, listeners,
backups and the last restore test; health alerts appear in the dashboard's alerts (and ntfy, once set up) with a link to it.

## 1. What runs where
| Piece | How it runs | Log |
|---|---|---|
| Postgres + dashboard API | `docker compose` project `ai-org` (`ai-org-postgres-1`, `ai-org-api-1`) | `docker compose logs api` |
| Worker (models, tasks, briefings, backups, health) | `aiorg-worker.service` (user `aiorg`, working tree on `main`) | `/srv/aiorg/artifacts/logs/aiorg-worker.log` |
| Build sessions | `build-runner.service` | `/srv/aiorg/artifacts/logs/build-runner.log` |
| Key check (one-shot) | `aiorg-keycheck.service` | `/srv/aiorg/artifacts/secrets-status.txt` |
Logs over 20 MB are rotated by the worker (`.1.gz` .. `.5.gz`). Database rows are the audit trail and are kept.

## 2. Start, stop, pause
- Pause all agent work (keeps everything up): Dashboard "Emergency stop", or `scripts/aiorgctl stop --reason "..."`;
  `scripts/aiorgctl resume`; `scripts/aiorgctl status`.
- Worker: `sudo -n systemctl stop|start|restart aiorg-worker.service`.
- Dashboard + DB: `docker compose up -d` / `docker compose stop`. Never `docker compose down -v` (deletes the data volume).
- Emergency (compromise): see SETUP §Emergency (stop units, sign out CLIs, revoke keys, remove deploy key, `tailscale logout`).

## 3. Backups and restore
- Nightly at 03:30 UTC (`AIORG_BACKUP_TIME`) into `/srv/aiorg/backups/<UTC stamp>/` (`db.dump`, `artifacts.tar.gz`,
  `manifest.json` with checksums and row counts), kept 14 days, the newest good set never deleted. A restore test into
  a throwaway Postgres runs weekly. Failures and "no good backup for 36 h" raise an alert.
- By hand: `uv run python -m app.ops.backup run` · `... list` · `... restore-test [STAMP]` · `... prune`.
- **Same disk as the data (G7):** copy `/srv/aiorg/backups/` off the machine yourself until an external destination exists.
- **Code copy (S23):** after the backup time the worker runs `git push origin main --tags` once a night with
  `aiorg`'s SSH key (never forced; a failure alerts and waits for the next night). `AIORG_GIT_PUSH_ENABLED=false`
  turns it off. It copies code and tags only, not the database backups.
- **Stuck tasks (S23):** a running task silent for twice its step timeout is requeued once, then moved to the failed
  list with an alert (Activity shows both). A task whose model call may have been received is not re-sent without
  your Retry.
- **Restore the live system from a set** (data loss since that set is accepted):
  1. `sudo -n systemctl stop aiorg-worker.service`; `docker compose stop api`
  2. `uv run python -m app.ops.backup restore-test STAMP` (proves the set is good first)
  3. `docker compose exec -T postgres psql -U aiorg -d postgres -c "drop database aiorg with (force)" -c "create database aiorg owner aiorg"`
  4. `docker compose exec -T postgres pg_restore -U aiorg -d aiorg --no-owner --exit-on-error < /srv/aiorg/backups/STAMP/db.dump`
  5. Artifacts if needed (entries are named `artifacts/...`; logs are not in the archive):
     `tar -xzf /srv/aiorg/backups/STAMP/artifacts.tar.gz -C /srv/aiorg`
  6. Check out the code that matches the set's revision (`manifest.json` "revision"; see §5), `docker compose up -d --build`,
     then `sudo -n systemctl start aiorg-worker.service`. Check System health and
     `docker inspect -f '{{.State.Health.Status}}' ai-org-api-1` (must say `healthy`; a curl to the Tailscale IP as
     `aiorg` is refused once the §6 egress guard is on).

## 4. Deploy (new code on main)
Never migrate while the old worker runs (it ignores newer gates). In this order:
1. `uv run python -m app.ops.backup run` (the pre-deploy set; note its stamp)
2. `docker tag ai-org-api ai-org-api:pre-deploy` (the image to roll back to)
3. Rehearse on a copy of that set: `docker build --network host -t aiorg-rehearse:new .` then
   `uv run python -m app.ops.rehearse --new-image aiorg-rehearse:new --old-image ai-org-api:pre-deploy`
   (must end `REHEARSAL OK`; nothing live is touched)
4. `sudo -n systemctl stop aiorg-worker.service`
5. `docker tag aiorg-rehearse:new ai-org-api:latest` then `docker compose up -d --no-build` (deploy the image that was
   rehearsed; `--build` fails on DNS behind the G8 firewall; the API container runs `alembic upgrade head` on start)
6. `sudo -n systemctl start aiorg-worker.service`; check System health, the worker log, one task end to end.
7. Afterwards: `docker rmi aiorg-rehearse:new` (same image as `latest`), `docker builder prune -f` now and then.

## 5. Rollback (a deploy went wrong)
Migrations 0007 and 0009 refuse to downgrade once data exists, so rollback = restore the pre-deploy set + previous code:
1. `sudo -n systemctl stop aiorg-worker.service`; `docker compose stop api`
2. `git checkout <previous tag or commit>` (e.g. `phase-d-done`; the worker runs from this tree)
3. Restore the pre-deploy set exactly as in §3 steps 3-4
4. `docker tag ai-org-api:pre-deploy ai-org-api` and `docker compose up -d --no-build`
5. `sudo -n systemctl start aiorg-worker.service`; check health as in §3 step 6. Work done after the backup is lost: re-enter it.
Demonstrated 2026-12-15 by `app.ops.rehearse` on the live backup: revision 0005 -> deploy 0010 healthy, data kept ->
rollback to 0005 healthy, 904/904 rows (docs/state/slices/S13.md).

## 6. Firewall and private access (root, founder)
`sudo bash scripts/bootstrap/s13-root-hardening.sh` shows the plan (dry run); `--apply` loads the coder egress guard
(user `aiorg` cannot open new connections to the LAN, Tailscale or the host's own addresses; all IPv6 except ::1);
`--apply --inbound [--lan-ports 445,...]` also closes inbound to SSH + Tailscale only; `--remove` undoes it.

## 7. Credentials
Claude CLI sign-in expires about every 30 days: `claude auth login` as `aiorg`. Secret files live in
`/srv/aiorg/secrets/*.env` (root, 0600); after a change `sudo -n systemctl start aiorg-keycheck.service` and restart the
worker. Revocation: SETUP §Emergency. `uv run python -m app.ops.secrets_audit` scans git, logs and the DB (prints
locations only, never values).
