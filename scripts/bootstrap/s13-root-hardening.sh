#!/usr/bin/env bash
# AI Org S13: network hardening. The founder runs this (it needs root; the builder can't).
# Read it before running. Idempotent: running it again replaces the same nftables table.
#
#   sudo bash scripts/bootstrap/s13-root-hardening.sh                  # dry run: print the rules only
#   sudo bash scripts/bootstrap/s13-root-hardening.sh --apply          # (a) egress guard
#   sudo bash scripts/bootstrap/s13-root-hardening.sh --apply --inbound [--lan-ports 139,445]
#                                                                      # (a) + (b) inbound firewall
#   sudo bash scripts/bootstrap/s13-root-hardening.sh --remove         # take it all out again
#
# (a) Egress guard (closes the S09/D-050 residual). NEW outbound connections made by processes of
#     user `aiorg` (the worker, build sessions, and the coder sandbox's slirp4netns, which runs as
#     aiorg in the host network) are refused when they go to: this host's own non-loopback
#     addresses (dashboard, Samba, LAN services), 10/8, 172.16/12, 192.168/16, 100.64/10
#     (Tailscale), 169.254/16, and ALL IPv6 except loopback (LAN devices have global IPv6
#     addresses, so a private-range list can't cover them; clients fall back to IPv4). Still
#     allowed: loopback (Postgres, the e2e and test stacks), DNS to the nameservers in
#     /etc/resolv.conf, and the public IPv4 internet (model APIs, Notion, GitHub).
#     Other users (you, root, tailscaled, Docker) are not affected.
#     If your ntfy server is on your LAN or tailnet: --allow-egress 192.168.1.20:80 (IPv4 only).
# (b) Inbound firewall (opt-in: --inbound). New connections from outside are accepted only via
#     Tailscale, SSH (22/tcp), Tailscale direct connections (41641/udp), DHCP and ICMP; it also
#     stops LAN/internet access to Docker-published ports (they stay reachable over Tailscale).
#     It CLOSES the other services that listen on all addresses today (Samba 139/445, 5580,
#     8090, 9090), including over IPv6, where this host has global (internet) addresses. To keep
#     some for your LAN only (never the internet): --lan-ports 139,445,5580
#
# Both live in one nftables table `inet aiorg_guard`, loaded at boot by aiorg-guard.service.
# After applying, a self-test runs as aiorg; if it fails, the table is removed again.
set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "Run with sudo: sudo bash $0 $*"; exit 1; }

APPLY=0 INBOUND=0 REMOVE=0 LAN_PORTS="" ALLOW_EGRESS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --apply) APPLY=1 ;;
    --inbound) INBOUND=1 ;;
    --remove) REMOVE=1 ;;
    --lan-ports) LAN_PORTS="${2:?--lan-ports needs a list like 139,445}"; shift ;;
    --allow-egress) ALLOW_EGRESS+=("${2:?--allow-egress needs IPv4:PORT}"); shift ;;
    *) echo "unknown option: $1"; exit 2 ;;
  esac
  shift
done

RULES=/etc/aiorg/guard.nft
UNIT=/etc/systemd/system/aiorg-guard.service
TABLE="inet aiorg_guard"
U=aiorg

if [[ $REMOVE -eq 1 ]]; then
  systemctl disable --now aiorg-guard.service 2>/dev/null || true
  nft delete table $TABLE 2>/dev/null || true
  rm -f "$UNIT" "$RULES"
  systemctl daemon-reload
  echo "Removed: table $TABLE, $UNIT, $RULES"
  exit 0
fi

id "$U" >/dev/null
command -v nft >/dev/null || { echo "nft not found: apt-get install -y nftables"; exit 1; }
[[ -z "$LAN_PORTS" || "$LAN_PORTS" =~ ^[0-9]+(,[0-9]+)*$ ]] || { echo "--lan-ports must look like 139,445"; exit 2; }

allow=""
# DNS only to the resolvers aiorg actually uses (systemd-resolved's 127.0.0.53 is loopback anyway)
while read -r ns; do
  [[ "$ns" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ && ! "$ns" =~ ^127\. ]] || continue
  allow+="    ip daddr $ns meta l4proto { tcp, udp } th dport 53 return"$'\n'
done < <(awk '$1 == "nameserver" {print $2}' /etc/resolv.conf 2>/dev/null)
for entry in "${ALLOW_EGRESS[@]}"; do
  [[ "$entry" =~ ^([0-9]{1,3}(\.[0-9]{1,3}){3}):([0-9]+)$ ]] || { echo "--allow-egress $entry: use IPv4:PORT"; exit 2; }
  allow+="    ip daddr ${BASH_REMATCH[1]} th dport ${BASH_REMATCH[3]} return"$'\n'
done

inbound=""
if [[ $INBOUND -eq 1 ]]; then
  lan_in="" lan_fwd=""
  if [[ -n "$LAN_PORTS" ]]; then
    ports="{ ${LAN_PORTS//,/, } }"
    lan_in="    ip saddr @lan4 meta l4proto { tcp, udp } th dport $ports accept
    ip6 saddr @lan6 meta l4proto { tcp, udp } th dport $ports accept"
    lan_fwd="    ip saddr @lan4 ct original proto-dst $ports accept
    ip6 saddr @lan6 ct original proto-dst $ports accept"
  fi
  inbound="
  chain inbound {
    type filter hook input priority filter; policy accept;
    ct state established,related accept
    ct state invalid drop
    iif \"lo\" accept
    iifname { \"tailscale0\", \"docker0\" } accept
    iifname \"br-*\" accept
    meta l4proto { icmp, ipv6-icmp } accept
    udp dport { 67, 68, 546, 41641 } accept
    tcp dport 22 accept
$lan_in
    counter drop comment \"new connections from outside Tailscale\"
  }

  chain published {
    type filter hook forward priority filter; policy accept;
    ct state established,related accept
    iifname { \"tailscale0\", \"docker0\" } accept
    iifname \"br-*\" accept
    iifname \"veth*\" accept
$lan_fwd
    ct status dnat counter drop comment \"Docker-published ports from outside Tailscale\"
  }"
fi

ruleset="table $TABLE {}
delete table $TABLE
table $TABLE {
  set private4 {
    type ipv4_addr; flags interval
    elements = { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 100.64.0.0/10, 169.254.0.0/16 }
  }
  set lan4 {
    type ipv4_addr; flags interval
    elements = { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16 }
  }
  set lan6 {
    type ipv6_addr; flags interval
    elements = { fc00::/7, fe80::/10 }
  }

  chain egress {
    type filter hook output priority filter; policy accept;
    meta skuid \"$U\" ct state new jump aiorg_new
  }

  chain aiorg_new {
    ip daddr 127.0.0.0/8 return
    ip6 daddr ::1 return
    oif \"lo\" counter reject comment \"this host's own addresses (they route via lo)\"
$allow    ip daddr @private4 counter reject comment \"private networks\"
    meta nfproto ipv6 counter reject comment \"no IPv6 egress: LAN devices have global IPv6 addresses\"
  }
$inbound
}"

echo "---- $RULES ----"
echo "$ruleset"
echo "----"
if [[ $APPLY -eq 0 ]]; then
  echo "Dry run: nothing changed. Add --apply (and --inbound for the inbound firewall)."
  exit 0
fi

mkdir -p /etc/aiorg
tmp="$(mktemp)"
printf '%s\n' "$ruleset" > "$tmp"
if ! nft -c -f "$tmp"; then rm -f "$tmp"; echo "nft rejected the rules: nothing changed"; exit 1; fi
install -m 0644 "$tmp" "$RULES"
rm -f "$tmp"

cat > "$UNIT" <<EOF
[Unit]
Description=AI Org network guard (S13): egress guard for user aiorg, optional inbound firewall
After=nftables.service
Before=network-pre.target aiorg-worker.service build-runner.service
Wants=network-pre.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/nft -f $RULES
ExecStop=/usr/sbin/nft delete table $TABLE

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable aiorg-guard.service >/dev/null
systemctl restart aiorg-guard.service

# ---- self-test, as aiorg. Both "blocked" probes target ports that are listening, so they
# would connect without the guard: a PASS there proves the rule, not a closed port. ----------
fail=0
probe() {  # probe ok|blocked HOST PORT LABEL
  local got=blocked
  if runuser -u "$U" -- timeout 8 bash -c "exec 3<>/dev/tcp/$2/$3" 2>/dev/null; then got=ok; fi
  if [[ "$got" == "$1" ]]; then echo "PASS  $4 ($got)"; else echo "FAIL  $4: expected $1, got $got"; fail=1; fi
}
lan_ip="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i = 1; i < NF; i++) if ($i == "src") print $(i + 1)}' | head -1)"
ts_ip="$(ip -4 addr show tailscale0 2>/dev/null | awk '/inet / {sub(/\/.*/, "", $2); print $2}' | head -1)"
probe ok 127.0.0.1 22 "loopback (127.0.0.1:22)"
probe ok api.anthropic.com 443 "public internet (api.anthropic.com:443)"
if [[ -n "$ts_ip" ]]; then probe blocked "$ts_ip" 22 "own Tailscale address $ts_ip:22"; fi
if [[ -n "$lan_ip" ]]; then probe blocked "$lan_ip" 22 "own LAN address $lan_ip:22"; fi
if [[ $fail -ne 0 ]]; then
  echo "Self-test FAILED: the table is removed again. Paste this output to the builder."
  nft delete table $TABLE || true
  systemctl disable aiorg-guard.service >/dev/null 2>&1 || true
  exit 1
fi
echo "Applied. Counters: sudo nft list table $TABLE   Undo: sudo bash $0 --remove"
