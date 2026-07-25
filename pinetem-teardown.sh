#!/usr/bin/env bash
#
# pinetem-teardown.sh — remove tc/netem shaping, take down the AP, and
# optionally restore your normal WiFi client connection.
#
# Run with sudo, or as a user with nmcli/tc/modprobe permissions.

set -euo pipefail

# ---------- defaults ----------
IFNAME="wlan0"
CON_NAME="PiNetEm"
EXISTING_CONN=""
DELETE_PROFILE=false
KEEP_SHAPING=false

usage() {
  cat <<'EOF'
Usage: sudo ./pinetem-teardown.sh [options]

Options:
  --ifname IFACE            Wireless interface (default: wlan0)
  --con-name NAME            NetworkManager AP connection name to tear down
                                    (default: PiNetEm)
  --existing-conn NAME     WiFi client connection to re-enable and bring back up
                                    (e.g. your home wifi profile). Skipped if not given.
  --delete                       Fully delete the AP connection profile instead of
                                    just disabling it
  --keep-shaping           Don't clear tc/netem rules (only tear down the AP)
  -h, --help                   Show this help

Examples:
  sudo ./pinetem-teardown.sh --existing-conn RUGI_NETGEAR_5G
  sudo ./pinetem-teardown.sh --existing-conn RUGI_NETGEAR_5G --delete
EOF
}

# ---------- arg parsing ----------
while [[ $# -gt 0 ]]; do
  case "$1" in
    --ifname) IFNAME="$2"; shift 2 ;;
    --con-name) CON_NAME="$2"; shift 2 ;;
    --existing-conn) EXISTING_CONN="$2"; shift 2 ;;
    --delete) DELETE_PROFILE=true; shift ;;
    --keep-shaping) KEEP_SHAPING=true; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 1 ;;
  esac
done

# ---------- 1. clear tc/netem shaping ----------
if [[ "$KEEP_SHAPING" == false ]]; then
  echo "==> Clearing tc/netem shaping on $IFNAME / ifb0"
  tc qdisc del dev "$IFNAME" root 2>/dev/null || true
  tc qdisc del dev "$IFNAME" ingress 2>/dev/null || true
  tc qdisc del dev ifb0 root 2>/dev/null || true
  ip link set ifb0 down 2>/dev/null || true
  rmmod ifb 2>/dev/null || true

  echo "==> tc state on $IFNAME (should just show default qdisc, no netem):"
  tc qdisc show dev "$IFNAME"
else
  echo "==> --keep-shaping set, leaving tc/netem rules in place."
fi

# ---------- 2. take down the AP ----------
echo "==> Taking down AP connection: $CON_NAME"
nmcli connection down "$CON_NAME" 2>/dev/null || true
nmcli connection modify "$CON_NAME" connection.autoconnect no 2>/dev/null || true

if [[ "$DELETE_PROFILE" == true ]]; then
  echo "==> Deleting AP connection profile: $CON_NAME"
  nmcli connection delete "$CON_NAME" 2>/dev/null || true
fi

# ---------- 3. restore original wifi client connection ----------
if [[ -n "$EXISTING_CONN" ]]; then
  echo "==> Restoring original connection: $EXISTING_CONN"
  nmcli connection modify "$EXISTING_CONN" connection.autoconnect yes
  nmcli connection up "$EXISTING_CONN"
fi

echo "==> Active connections:"
nmcli connection show --active
ip addr show "$IFNAME" | grep -E "inet " || true

echo "==> Done."
