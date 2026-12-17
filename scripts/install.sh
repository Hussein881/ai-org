#!/usr/bin/env bash
# AI Org installer: from a fresh `git clone` to a running organization on one Ubuntu server.
#
#   git clone https://github.com/Hussein881/ai-org.git && cd ai-org
#   sudo bash scripts/install.sh                         # interactive: asks for your email and password
#   sudo bash scripts/install.sh --check                 # preflight only: changes nothing
#
# Options
#   --email ADDR          dashboard login email (default: asks; non-interactive: founder@localhost)
#   --password-file FILE  read the dashboard password from FILE (first line). Without it the
#                         installer asks, or (no terminal) makes a random one and saves it to
#                         /home/aiorg/ai-org/var/initial-password (mode 0600)
#   --bind-ip IP          address the dashboard listens on (default: this machine's Tailscale IPv4
#                         if Tailscale is up, else 127.0.0.1, reachable through an SSH tunnel)
#   --port N              dashboard port (default 8000)
#   --with-tailscale      also install the Tailscale package (you still run `sudo tailscale up`)
#   --git-push            keep the worker's nightly `git push origin main` (off by default: set
#                         your own `origin` first)
#   --skip-login          don't run the Claude Code / Codex sign-ins (do them later, see docs/INSTALL.md)
#   --refresh             an existing /home/aiorg/ai-org is moved aside (kept) and replaced by this copy
#   --yes                 don't ask before changing the machine
#
# What it does, in order (each step is safe to run again):
#   1. checks the machine (Ubuntu with systemd, x86_64 or arm64, memory and disk)
#   2. installs packages: git, curl, bubblewrap, slirp4netns, uidmap, Node.js LTS, Docker Engine
#      with the rootless extras and Compose (nobody is added to the docker group)
#   3. creates the service user `aiorg` (no password, no sudo) and keeps its services running
#   4. creates /srv/aiorg (workspaces, backups, artifacts) and empty key files in
#      /srv/aiorg/secrets (root only, 0600)
#   5. puts this repository at /home/aiorg/ai-org (the worker and the dashboard run from there)
#   6. installs, as aiorg: uv with Python 3.12, the Python packages, Claude Code, the Codex CLI,
#      and rootless Docker
#   7. writes /home/aiorg/ai-org/.env (random database password and session secret, your login),
#      builds the dashboard image and starts Postgres and the dashboard
#   8. installs and starts aiorg-worker.service, and a narrow sudo rule so aiorg can only
#      start/stop/restart its own services
#   9. signs in Claude Code and Codex as aiorg (interactive; skip with --skip-login)
#  10. checks the dashboard answers and prints what is left for you
#
# What it never does: store or print an API key, change sshd, open firewall ports, log in to
# Tailscale, or give aiorg general sudo. API keys go in /srv/aiorg/secrets by your own hand.
set -euo pipefail

AIORG=aiorg
AIORG_HOME=/home/$AIORG
DEST=$AIORG_HOME/ai-org
SRV=/srv/aiorg
SECRETS=$SRV/secrets
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export DEBIAN_FRONTEND=noninteractive

EMAIL="" PASSWORD_FILE="" BIND_IP="" PORT=8000
WITH_TAILSCALE=0 GIT_PUSH=0 SKIP_LOGIN=0 REFRESH=0 YES=0 CHECK=0

usage() { sed -n '2,24p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }
while [[ $# -gt 0 ]]; do
  case $1 in
    --email) EMAIL=${2:?--email needs a value}; shift ;;
    --password-file) PASSWORD_FILE=${2:?--password-file needs a path}; shift ;;
    --bind-ip) BIND_IP=${2:?--bind-ip needs a value}; shift ;;
    --port) PORT=${2:?--port needs a value}; shift ;;
    --with-tailscale) WITH_TAILSCALE=1 ;;
    --git-push) GIT_PUSH=1 ;;
    --skip-login) SKIP_LOGIN=1 ;;
    --refresh) REFRESH=1 ;;
    --yes|-y) YES=1 ;;
    --check) CHECK=1 ;;
    -h|--help) usage 0 ;;
    *) echo "Unknown option: $1"; usage 2 ;;
  esac
  shift
done

say()  { printf '\n\033[1m== %s\033[0m\n' "$*"; }
note() { printf '   %s\n' "$*"; }
warn() { printf '   \033[33mWARNING:\033[0m %s\n' "$*"; }
die()  { printf '\n\033[31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }
# stdin and stderr: read_password runs inside $(...), where stdout is a pipe; prompts go to stderr
interactive() { [[ -t 0 && -t 2 ]]; }
valid_email() { [[ $1 =~ ^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$ || $1 == founder@localhost ]]; }

[[ $PORT =~ ^[0-9]+$ ]] && (( PORT > 0 && PORT < 65536 )) || die "--port must be a number from 1 to 65535"
[[ -z $BIND_IP || $BIND_IP =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || die "--bind-ip must be an IPv4 address"
[[ -z $EMAIL ]] || valid_email "$EMAIL" || die "--email does not look like an email address (letters, digits and . _ % + - only)"
[[ -z $PASSWORD_FILE || -r $PASSWORD_FILE ]] || die "--password-file $PASSWORD_FILE is not readable"

# ---------------------------------------------------------------------------------------------
# 1. Preflight
# ---------------------------------------------------------------------------------------------
preflight() {
  say "1. Checking this machine"
  local ok=1
  if [[ $EUID -ne 0 ]]; then note "not root: run it with sudo (sudo bash scripts/install.sh)"; ok=0; fi
  if [[ -r /etc/os-release ]]; then
    . /etc/os-release
    note "OS: ${PRETTY_NAME:-unknown}"
    [[ ${ID:-} == ubuntu ]] || warn "not Ubuntu; this installer is written and tested for Ubuntu 24.04 or newer"
  fi
  [[ -d /run/systemd/system ]] || { note "systemd is not running (containers and WSL1 are not supported)"; ok=0; }
  case $(uname -m) in x86_64|aarch64) note "CPU: $(uname -m), $(nproc) cores" ;; *) note "CPU $(uname -m) is not supported"; ok=0 ;; esac
  local mem_gb disk_gb
  mem_gb=$(awk '/MemTotal/ {printf "%d", $2/1048576}' /proc/meminfo)
  disk_gb=$(df -BG --output=avail / | tail -1 | tr -dc 0-9)
  note "memory: ${mem_gb} GB, free disk on /: ${disk_gb} GB"
  (( mem_gb >= 4 )) || warn "less than 4 GB of memory: builds and the coder sandbox may run out"
  (( disk_gb >= 20 )) || warn "less than 20 GB free: Docker images, workspaces and backups need room"
  if [[ -r /proc/sys/kernel/apparmor_restrict_unprivileged_userns ]]; then
    note "AppArmor user-namespace restriction: $(cat /proc/sys/kernel/apparmor_restrict_unprivileged_userns) (1 means profiles are needed for bwrap and rootless Docker; step 2 checks them)"
  fi
  if [[ -f $SRC/pyproject.toml && -f $SRC/docker-compose.yml ]]; then note "repository: $SRC"
  else note "run this from inside the cloned ai-org folder"; ok=0; fi
  if command -v ss >/dev/null && [[ -n $(ss -Hltn "sport = :$PORT") ]]; then
    if [[ -f $DEST/.env ]]; then note "port $PORT is in use (an earlier install is probably running; it will be reused)"
    else warn "port $PORT is already in use: pass --port to pick another"; fi
  fi
  [[ $ok == 1 ]] || die "preflight failed (see above)"
  note "preflight OK"
}

preflight
if [[ $CHECK == 1 ]]; then exit 0; fi

if [[ $YES != 1 ]] && interactive; then
  printf '\nThis installs packages and creates the user %s, %s and %s.\nContinue? [y/N] ' "$AIORG" "$SRV" "$DEST"
  read -r answer
  [[ $answer =~ ^[Yy] ]] || die "stopped; nothing was changed"
fi

# ---------------------------------------------------------------------------------------------
# 2. Packages
# ---------------------------------------------------------------------------------------------
apparmor_userns_profile() { # $1 = binary; Docker's documented fix for Ubuntu's userns restriction
  local bin=$1 name
  name=$(echo "${bin#/}" | tr / .)
  [[ -r /proc/sys/kernel/apparmor_restrict_unprivileged_userns ]] || return 0
  [[ $(cat /proc/sys/kernel/apparmor_restrict_unprivileged_userns) == 1 ]] || return 0
  # a profile that already names the binary (Ubuntu ships some, e.g. bwrap-userns-restrict) wins
  if [[ -n $(grep -lsF -- "$bin" /etc/apparmor.d/* 2>/dev/null) ]]; then
    note "AppArmor: a profile for $bin exists"; return 0
  fi
  cat > "/etc/apparmor.d/$name" <<EOF
# Written by the AI Org installer: lets $bin create user namespaces (Ubuntu restricts this by
# default). The coder sandbox (bubblewrap) and rootless Docker both need it.
abi <abi/4.0>,
include <tunables/global>

"$bin" flags=(unconfined) {
  userns,
  include if exists <local/$name>
}
EOF
  apparmor_parser -r "/etc/apparmor.d/$name" && note "AppArmor: profile written for $bin"
}

packages() {
  say "2. Installing packages"
  apt-get update -q
  apt-get -y -q install ca-certificates curl gnupg git jq unzip build-essential acl \
    python3 bubblewrap slirp4netns uidmap dbus-user-session fuse-overlayfs util-linux iproute2

  local node_major
  node_major=$(node -v 2>/dev/null | sed -E 's/^v([0-9]+).*/\1/' || true)
  if [[ ${node_major:-0} -lt 20 ]]; then
    note "installing Node.js LTS (the Codex CLI needs it)"
    curl -fsSL https://deb.nodesource.com/setup_lts.x | bash -
    apt-get -y -q install nodejs
  fi
  note "node $(node -v)"

  if ! command -v docker >/dev/null; then
    note "installing Docker Engine"
    curl -fsSL https://get.docker.com | sh
    # AI Org uses rootless Docker only; the root daemon get.docker.com starts is not needed.
    # (A Docker that was already installed is left as it is: other things may use it.)
    systemctl disable --now docker.service docker.socket >/dev/null 2>&1 || true
    note "root Docker daemon turned off (AI Org runs Docker rootless as aiorg)"
  fi
  apt-get -y -q install docker-ce-rootless-extras docker-compose-plugin \
    || warn "docker-ce-rootless-extras or docker-compose-plugin not found in apt (Docker not from get.docker.com?)"
  command -v dockerd-rootless-setuptool.sh >/dev/null || die "dockerd-rootless-setuptool.sh is missing; install docker-ce-rootless-extras"
  note "$(docker --version)"

  if [[ $WITH_TAILSCALE == 1 ]] && ! command -v tailscale >/dev/null; then
    curl -fsSL https://tailscale.com/install.sh | sh
    note "Tailscale installed (not logged in: run 'sudo tailscale up' yourself)"
  fi

  apparmor_userns_profile /usr/bin/bwrap
  apparmor_userns_profile /usr/bin/rootlesskit
}

# ---------------------------------------------------------------------------------------------
# 3. Service user
# ---------------------------------------------------------------------------------------------
service_user() {
  say "3. Service user $AIORG"
  if id "$AIORG" >/dev/null 2>&1; then note "$AIORG exists"
  else adduser --disabled-password --gecos "AI Org" "$AIORG" >/dev/null; note "$AIORG created"; fi
  if ! grep -q "^$AIORG:" /etc/subuid || ! grep -q "^$AIORG:" /etc/subgid; then
    usermod --add-subuids 231072-296607 --add-subgids 231072-296607 "$AIORG"
    note "subordinate uid/gid range added (rootless Docker needs one)"
  fi
  if [[ " $(id -nG "$AIORG") " =~ \ (docker|sudo|admin)\  ]]; then
    warn "$AIORG is in the docker/sudo group: that is root-equivalent; remove it (gpasswd -d $AIORG docker)"
  fi
  loginctl enable-linger "$AIORG"
  AIORG_UID=$(id -u "$AIORG")
  systemctl start "user@$AIORG_UID.service"
  for _ in $(seq 1 20); do [[ -S /run/user/$AIORG_UID/bus ]] && break; sleep 0.5; done
  note "uid $AIORG_UID, user services kept running (linger)"
}

# Run a command as aiorg with a proper user session (rootless Docker and systemctl --user need it).
as_aiorg() {
  sudo -u "$AIORG" -H env XDG_RUNTIME_DIR="/run/user/$AIORG_UID" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$AIORG_UID/bus" \
    DOCKER_HOST="unix:///run/user/$AIORG_UID/docker.sock" \
    PATH="$AIORG_HOME/.local/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin" \
    bash -c "cd ~ && $1"
}

# ---------------------------------------------------------------------------------------------
# 4. Folders and key files
# ---------------------------------------------------------------------------------------------
folders() {
  say "4. Folders and key files"
  mkdir -p "$SRV"/{secrets,workspaces,backups,artifacts/logs}
  chown root:root "$SECRETS"; chmod 0700 "$SECRETS"
  chown -R "$AIORG:$AIORG" "$SRV"/{workspaces,backups,artifacts}
  if [[ ! -f $SECRETS/providers.env ]]; then
    cat > "$SECRETS/providers.env" <<'EOF'
# Model provider keys, read by the worker. Edit with: sudo nano /srv/aiorg/secrets/providers.env
# All are optional: the org runs on the signed-in Claude Code and Codex CLIs. Never paste a key
# anywhere else (chat, prompts, Markdown, git).
GEMINI_API_KEY=
OPENROUTER_API_KEY=
# PAID. With a key set, some roles use it routinely (Engineering Director, Chief of Staff chat, news
# scout, QA summaries) and more roles switch to it once Claude usage passes 70% (config/model_policy.yaml).
# Set a monthly spend limit for its workspace in the Anthropic Console before adding it.
ANTHROPIC_API_KEY=
EOF
    note "created $SECRETS/providers.env (empty)"
  fi
  if [[ ! -f $SECRETS/notify.env ]]; then
    cat > "$SECRETS/notify.env" <<'EOF'
# Notifications, read by the worker. Edit with: sudo nano /srv/aiorg/secrets/notify.env
# Notion inbox (optional): an internal integration token and the inbox database id.
NOTION_TOKEN=
NOTION_INBOX_DB_ID=
# ntfy push for critical alerts (optional).
NTFY_URL=
NTFY_TOPIC=
NTFY_TOKEN=
EOF
    note "created $SECRETS/notify.env (empty)"
  fi
  chown root:root "$SECRETS"/*.env; chmod 0600 "$SECRETS"/*.env
  # Non-secret worker settings (systemd reads it; the dashboard never does).
  if [[ ! -f $SRV/worker.env ]]; then
    {
      echo "# AI Org worker settings (AIORG_* names from app/config.py). Restart the worker after editing:"
      echo "#   sudo systemctl restart aiorg-worker"
      echo "AIORG_GIT_PUSH_ENABLED=$([[ $GIT_PUSH == 1 ]] && echo true || echo false)"
    } > "$SRV/worker.env"
    chmod 0644 "$SRV/worker.env"
    note "created $SRV/worker.env (nightly git push: $([[ $GIT_PUSH == 1 ]] && echo on || echo off))"
  fi
}

# ---------------------------------------------------------------------------------------------
# 5. Repository at /home/aiorg/ai-org
# ---------------------------------------------------------------------------------------------
repository() {
  say "5. Repository at $DEST"
  if [[ $SRC == "$DEST" ]]; then
    note "already running from $DEST"
  elif [[ -e $DEST && $REFRESH == 1 ]]; then
    local old
    old="$DEST.old-$(date +%Y%m%d-%H%M%S)"
    mv "$DEST" "$old"; cp -a "$SRC" "$DEST"
    [[ -f $old/.env ]] && cp -p "$old/.env" "$DEST/.env" && note "kept the existing .env (same database password)"
    note "old copy moved to $old (not deleted)"
  elif [[ -e $DEST ]]; then
    note "$DEST exists and is kept as it is (pass --refresh to replace it with this copy)"
  else
    cp -a "$SRC" "$DEST"; note "copied $SRC"
  fi
  if [[ -f $DEST/.git ]] && grep -q '^gitdir: ' "$DEST/.git"; then
    die "$DEST/.git points into another repository (a git worktree); clone the repository normally instead"
  fi
  chown -R "$AIORG:$AIORG" "$DEST"
  # the org commits its own work; give it an identity in this repository only
  as_aiorg "cd '$DEST' && { git config user.name >/dev/null || git config user.name 'AI Org'; } \
    && { git config user.email >/dev/null || git config user.email 'aiorg@localhost'; } \
    && git rev-parse --abbrev-ref HEAD" \
    | sed 's/^/   branch: /'
}

# ---------------------------------------------------------------------------------------------
# 6. Toolchain as aiorg
# ---------------------------------------------------------------------------------------------
toolchain() {
  say "6. uv, Python 3.12, Claude Code, Codex CLI, rootless Docker (as $AIORG)"
  as_aiorg 'test -x ~/.local/bin/uv || curl -LsSf https://astral.sh/uv/install.sh | sh' >/dev/null
  as_aiorg '~/.local/bin/uv python install 3.12' >/dev/null
  as_aiorg "cd '$DEST' && ~/.local/bin/uv sync --frozen --quiet"
  note "$(as_aiorg '~/.local/bin/uv --version'), Python packages in $DEST/.venv"

  if as_aiorg 'test -x ~/.local/bin/claude'; then note "Claude Code already installed"
  else as_aiorg 'curl -fsSL https://claude.ai/install.sh | bash' >/dev/null; fi
  note "Claude Code $(as_aiorg '~/.local/bin/claude --version 2>/dev/null' || echo '(installed)')"

  if as_aiorg 'command -v codex >/dev/null'; then note "Codex CLI already installed"
  else
    as_aiorg 'npm install -g --silent --prefix ~/.local @openai/codex' >/dev/null
  fi
  note "Codex CLI $(as_aiorg 'codex --version 2>/dev/null' || echo '(installed)')"

  grep -qs 'ANTHROPIC_API_KEY' "$AIORG_HOME"/.bashrc "$AIORG_HOME"/.profile \
    && warn "ANTHROPIC_API_KEY is set in $AIORG's shell files: remove it, or Claude Code bills the API" || true

  if as_aiorg 'systemctl --user is-active --quiet docker'; then
    note "rootless Docker already running"
  else
    as_aiorg 'dockerd-rootless-setuptool.sh install' >/dev/null
    as_aiorg 'systemctl --user enable --now docker' >/dev/null 2>&1
  fi
  grep -qs 'DOCKER_HOST=' "$AIORG_HOME/.bashrc" \
    || echo 'export DOCKER_HOST=unix:///run/user/$(id -u)/docker.sock' >> "$AIORG_HOME/.bashrc"
  grep -qs '.local/bin' "$AIORG_HOME/.bashrc" \
    || echo 'export PATH="$HOME/.local/bin:$PATH"' >> "$AIORG_HOME/.bashrc"
  chown "$AIORG:$AIORG" "$AIORG_HOME/.bashrc"
  as_aiorg 'docker info --format "rootless Docker {{.ServerVersion}}"' | sed 's/^/   /' \
    || die "rootless Docker does not answer; see docs/INSTALL.md (Troubleshooting)"

  as_aiorg "bwrap --ro-bind / / --unshare-user --unshare-net --dev /dev true" \
    && note "coder sandbox (bubblewrap): OK" \
    || warn "bubblewrap cannot create a sandbox; coding tasks will refuse to run (see docs/INSTALL.md)"
}

# ---------------------------------------------------------------------------------------------
# 7. .env, dashboard image, Postgres and dashboard
# ---------------------------------------------------------------------------------------------
read_password() {
  local pw pw2
  if [[ -n $PASSWORD_FILE ]]; then
    pw=$(head -n1 "$PASSWORD_FILE")
  elif interactive; then
    while :; do
      read -rsp "   Dashboard password (12+ characters): " pw; echo >&2
      read -rsp "   Repeat: " pw2; echo >&2
      [[ $pw == "$pw2" && ${#pw} -ge 12 ]] && break
      echo "   They differ or are shorter than 12 characters; try again." >&2
    done
  else
    pw=$(head -c 18 /dev/urandom | base64 | tr -d '/+=' )
    install -d -o "$AIORG" -g "$AIORG" -m 0700 "$DEST/var"
    install -o "$AIORG" -g "$AIORG" -m 0600 /dev/null "$DEST/var/initial-password"
    printf '%s\n' "$pw" > "$DEST/var/initial-password"
    note "no terminal: a random password was saved to $DEST/var/initial-password (read it, then delete it)" >&2
  fi
  [[ ${#pw} -ge 12 ]] || die "the password must have at least 12 characters"
  # argon2 hash from the project's own environment; the password goes over stdin only
  printf '%s\n' "$pw" | as_aiorg "cd '$DEST' && .venv/bin/python -c 'import sys; from argon2 import PasswordHasher; print(PasswordHasher().hash(sys.stdin.readline().rstrip(\"\\n\")))'"
}

env_file() {
  say "7. Dashboard and database"
  local env=$DEST/.env
  if [[ -z $BIND_IP ]]; then
    BIND_IP=$(tailscale ip -4 2>/dev/null | head -1 || true)
    [[ -n $BIND_IP ]] || BIND_IP=127.0.0.1
  fi
  if [[ -f $env ]] && grep -q '^POSTGRES_PASSWORD=.' "$env"; then
    note "$env exists: keeping its database password, secret and login"
    sed -i "s/^AIORG_BIND_IP=.*/AIORG_BIND_IP=$BIND_IP/; s/^AIORG_API_PORT=.*/AIORG_API_PORT=$PORT/" "$env"
    if [[ -n $EMAIL || -n $PASSWORD_FILE ]]; then
      [[ -n $EMAIL ]] && sed -i "s|^AIORG_FOUNDER_EMAIL=.*|AIORG_FOUNDER_EMAIL=$EMAIL|" "$env"
      if [[ -n $PASSWORD_FILE ]]; then
        local hash; hash=$(read_password)
        ( umask 077
          grep -v '^AIORG_FOUNDER_PASSWORD_HASH=' "$env" > "$env.tmp"
          echo "AIORG_FOUNDER_PASSWORD_HASH='$hash'" >> "$env.tmp" )
        mv "$env.tmp" "$env"
      fi
      note "login updated"
    fi
  else
    if [[ -z $EMAIL ]]; then
      while interactive; do
        read -rp "   Dashboard login email: " EMAIL
        valid_email "$EMAIL" && break
        echo "   That does not look like an email address; try again." >&2
      done
      EMAIL=${EMAIL:-founder@localhost}
    fi
    local hash
    hash=$(read_password)
    umask 077
    cat > "$env" <<EOF
# Written by scripts/install.sh on $(date -u +%F). Never commit this file.
POSTGRES_PASSWORD=$(head -c 24 /dev/urandom | base64 | tr -d '/+=')
AIORG_SESSION_SECRET=$(head -c 48 /dev/urandom | base64 | tr -d '/+=')
AIORG_BIND_IP=$BIND_IP
AIORG_API_PORT=$PORT
AIORG_FOUNDER_EMAIL=$EMAIL
AIORG_FOUNDER_PASSWORD_HASH='$hash'
EOF
    umask 022
    note "wrote $env (random database password and session secret)"
  fi
  chown "$AIORG:$AIORG" "$env"; chmod 0600 "$env"

  note "building the dashboard image (first time: several minutes)"
  as_aiorg "cd '$DEST' && docker build --network host -q -t ai-org-api:latest . >/dev/null"
  as_aiorg "cd '$DEST' && docker compose up -d --no-build" 2>&1 | sed 's/^/   /'
  note "waiting for the dashboard to report healthy"
  local state=""
  for _ in $(seq 1 60); do
    state=$(as_aiorg "docker inspect -f '{{.State.Health.Status}}' ai-org-api-1 2>/dev/null" || true)
    [[ $state == healthy ]] && break
    sleep 3
  done
  [[ $state == healthy ]] || die "the dashboard did not become healthy; see: sudo -iu $AIORG docker compose -f $DEST/docker-compose.yml logs api"
  note "dashboard healthy (database migrated, login account created)"
}

# ---------------------------------------------------------------------------------------------
# 8. Worker service and the narrow sudo rule
# ---------------------------------------------------------------------------------------------
services() {
  say "8. Worker service"
  install -d -o root -g root -m 0755 /usr/local/lib/aiorg
  install -o root -g root -m 0755 "$DEST/scripts/ops/keycheck.sh" /usr/local/lib/aiorg/keycheck.sh
  install -o root -g root -m 0755 "$DEST/scripts/build-runner.sh" /usr/local/lib/aiorg/build-runner.sh
  local u
  for u in aiorg-worker aiorg-keycheck build-runner; do
    sed -e "s#/run/user/1001#/run/user/$AIORG_UID#g" -e "s#user@1001.service#user@$AIORG_UID.service#g" \
      "$DEST/scripts/ops/systemd/$u.service" > "/etc/systemd/system/$u.service"
    chmod 0644 "/etc/systemd/system/$u.service"
  done
  systemctl daemon-reload
  systemctl enable --now aiorg-worker.service >/dev/null 2>&1
  note "aiorg-worker.service enabled and started (build-runner.service installed, not enabled: it is for developing AI Org itself)"

  local sc=/usr/bin/systemctl sudoers=/etc/sudoers.d/aiorg
  cat > "$sudoers.tmp" <<EOF
# AI Org: the only root commands $AIORG may run (no password). Edit with: sudo visudo -f $sudoers
Cmnd_Alias AIORG_SVC = $sc start aiorg-worker.service, $sc stop aiorg-worker.service, $sc restart aiorg-worker.service, \\
                       $sc start build-runner.service, $sc stop build-runner.service, $sc restart build-runner.service, \\
                       $sc start aiorg-keycheck.service
$AIORG ALL=(root) NOPASSWD: AIORG_SVC
EOF
  chmod 0440 "$sudoers.tmp"
  if visudo -cf "$sudoers.tmp" >/dev/null; then mv -f "$sudoers.tmp" "$sudoers"; note "sudo rule installed ($sudoers)"
  else rm -f "$sudoers.tmp"; warn "the sudo rule failed validation and was not installed"; fi
}

# ---------------------------------------------------------------------------------------------
# 9. CLI sign-ins (interactive)
# ---------------------------------------------------------------------------------------------
signins() {
  say "9. Sign in Claude Code and Codex (as $AIORG)"
  local claude_ok=0 codex_ok=0
  as_aiorg 'claude auth status >/dev/null 2>&1' && claude_ok=1
  as_aiorg 'codex login status >/dev/null 2>&1' && codex_ok=1
  if [[ $SKIP_LOGIN == 1 ]] || ! interactive; then
    note "skipped (--skip-login or no terminal). Claude Code signed in: $claude_ok, Codex signed in: $codex_ok"
    return
  fi
  if [[ $claude_ok == 1 ]]; then note "Claude Code is already signed in"
  else
    note "Claude Code: choose your Claude subscription; open the link it prints on any device and paste the code back."
    as_aiorg 'claude auth login --claudeai' || warn "Claude Code sign-in did not finish; run it later (docs/INSTALL.md)"
  fi
  if [[ $codex_ok == 1 ]]; then note "Codex is already signed in"
  else
    note "Codex (the Chief of Staff, optional): sign in with ChatGPT via the code it prints. Ctrl-C skips it."
    as_aiorg 'codex login --device-auth' || warn "Codex sign-in skipped; run it later (docs/INSTALL.md)"
  fi
  as_aiorg 'chmod 600 ~/.codex/auth.json 2>/dev/null || true'
  systemctl restart aiorg-worker.service
}

# ---------------------------------------------------------------------------------------------
# 10. Final check
# ---------------------------------------------------------------------------------------------
finish() {
  say "10. Final check"
  as_aiorg "docker exec ai-org-api-1 python -c \"import urllib.request as u; print(u.urlopen('http://127.0.0.1:8000/api/health').read().decode())\"" \
    | sed 's/^/   dashboard health: /'
  sleep 3
  note "worker: $(systemctl is-active aiorg-worker.service)"
  systemctl start aiorg-keycheck.service 2>/dev/null || true
  [[ -r $SRV/artifacts/keycheck.txt ]] && sed 's/^/   keys: /' "$SRV/artifacts/keycheck.txt" | grep -v '^   keys: #' || true

  local url="http://$BIND_IP:$PORT"
  cat <<EOF

Done. AI Org is running.

  Dashboard:  $url
EOF
  if [[ $BIND_IP == 127.0.0.1 ]]; then
    cat <<EOF
              (local only: from your laptop run
               ssh -N -L $PORT:127.0.0.1:$PORT <you>@<this-server>   and open http://localhost:$PORT)
EOF
  fi
  cat <<EOF
  Login:      the email and password you chose
  Logs:       $SRV/artifacts/logs/aiorg-worker.log

Left for you (docs/INSTALL.md explains each):
  1. Tell the org who you are: rewrite $DEST/constitution/founder.md (agents read it on
     every call; the one in the repository is the original founder's), then: sudo systemctl restart aiorg-worker
  2. Optional keys: sudo nano $SECRETS/providers.env  and  $SECRETS/notify.env,
     then: sudo systemctl restart aiorg-worker  and  sudo systemctl start aiorg-keycheck
  3. If you skipped a sign-in: sudo -iu $AIORG claude auth login   /   sudo -iu $AIORG codex login --device-auth
  4. Optional hardening (egress guard and inbound firewall): read and run
     sudo bash $DEST/scripts/bootstrap/s13-root-hardening.sh
EOF
}

packages
service_user
folders
repository
toolchain
env_file
services
signins
finish
