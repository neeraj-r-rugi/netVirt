#!/usr/bin/env bash
#
# pinetem-setup.sh — bring up a WiFi AP (via NetworkManager) and leave it
# ready for use. Network shaping (tc/netem) is handled separately.
#
# Run with sudo, or as a user with nmcli permissions.

set -euo pipefail

# ---------- defaults ----------
IFNAME="wlan0"
CON_NAME="PiNetEm"
SSID=""
PSK=""
BAND="bg"
EXISTING_CONN=""

usage() {
  cat <<'EOF'
Usage: sudo ./pinetem-setup.sh --psk PASSWORD [options]

Required:
  --psk PASSWORD           WPA2-PSK password, 8-63 characters

Options:
  --ifname IFACE            Wireless interface (default: wlan0)
  --con-name NAME            NetworkManager connection name for the AP (default: PiNetEm)
  --ssid SSID                 SSID to broadcast (default: same as --con-name)
  --band {bg|a}                WiFi band (default: bg)
  --existing-conn NAME     Existing WiFi client connection to take down and
                                    disable autoconnect on (e.g. your home wifi
                                    profile). Skipped if not given.
  -h, --help                   Show this help

Examples:
  sudo ./pinetem-setup.sh --psk rugi12345
  sudo ./pinetem-setup.sh --psk rugi12345 --existing-conn RUGI_NETGEAR_5G
EOF
}

# ---------- arg parsing ----------
while [[ $# -gt 0 ]]; do
  case "$1" in
    --ifname) IFNAME="$2"; shift 2 ;;
    --con-name) CON_NAME="$2"; shift 2 ;;
    --ssid) SSID="$2"; shift 2 ;;
    --psk) PSK="$2"; shift 2 ;;
    --band) BAND="$2"; shift 2 ;;
    --existing-conn) EXISTING_CONN="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 1 ;;
  esac
done

[[ -z "$SSID" ]] && SSID="$CON_NAME"

if [[ -z "$PSK" ]]; then
  echo "Error: --psk is required" >&2; exit 1
fi
if (( ${#PSK} < 8 || ${#PSK} > 63 )); then
  echo "Error: --psk must be 8-63 characters (got ${#PSK})" >&2; exit 1
fi

# ---------- 1. take down existing wifi client connection ----------
if [[ -n "$EXISTING_CONN" ]]; then
  echo "==> Taking down existing connection: $EXISTING_CONN"
  nmcli connection down "$EXISTING_CONN" || true
  nmcli connection modify "$EXISTING_CONN" connection.autoconnect no
fi

# ---------- 2. create/refresh the AP profile ----------
echo "==> Configuring AP profile: $CON_NAME (ssid=$SSID, ifname=$IFNAME)"
if nmcli -t -f NAME connection show | grep -qx "$CON_NAME"; then
  echo "    Profile already exists, updating it in place."
else
  nmcli connection add type wifi ifname "$IFNAME" con-name "$CON_NAME" ssid "$SSID"
fi

nmcli connection modify "$CON_NAME" 802-11-wireless.ssid "$SSID"
nmcli connection modify "$CON_NAME" 802-11-wireless.mode ap
nmcli connection modify "$CON_NAME" 802-11-wireless.band "$BAND"
nmcli connection modify "$CON_NAME" wifi-sec.key-mgmt wpa-psk
nmcli connection modify "$CON_NAME" wifi-sec.psk "$PSK"
nmcli connection modify "$CON_NAME" ipv4.method shared
nmcli connection modify "$CON_NAME" connection.autoconnect yes

echo "==> Bringing up $CON_NAME"
nmcli connection up "$CON_NAME"

echo "==> Active connections:"
nmcli connection show --active
ip addr show "$IFNAME" | grep -E "inet " || true

echo "==> AP is ready. Apply netem shaping separately if/when needed."

sudo modprobe ifb numifbs=1
sudo ip link set ifb0 up
sudo tc qdisc add dev wlan0 handle ffff: ingress
sudo tc filter add dev wlan0 parent ffff: protocol ip u32 match u32 0 0 action mirred egress redirect dev ifb0

echo "==> ifb0 setup complete. You can now run netVirt to apply shaping."
