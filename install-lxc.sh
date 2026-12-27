#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ $(id -u) != 0 ]]; then echo "Run inside a fresh Debian 13 LXC as root." >&2; exit 1; fi
if [[ -x /usr/sbin/pct || -d /etc/pve ]]; then echo "Do not run on the Proxmox host." >&2; exit 1; fi
if [[ -e /etc/unidi/gateway.json || -e /etc/systemd/system/unidi-gateway.service || -e /etc/doorglance/gateway.json || -e /etc/systemd/system/doorglance-gateway.service ]]; then
 echo "Existing gateway detected. No changes made. Back up the existing installation; this is a fresh-install package." >&2; exit 1
fi
. /etc/os-release
[[ "$ID" == debian && "$VERSION_ID" == 13 ]] || { echo "Debian 13 required." >&2; exit 1; }
for f in gateway.py configure.py check.py pair.py entrypoint.sh VERSION doorglance-gateway.service; do
  [[ -f "$f" ]] || { echo "Missing required file: $f" >&2; exit 1; }
done
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3 python3-aiohttp ffmpeg openssl ca-certificates qrencode
getent group doorglance >/dev/null || groupadd --system doorglance
id doorglance >/dev/null 2>&1 || useradd --system --gid doorglance --no-create-home --shell /usr/sbin/nologin doorglance
install -d -m 0755 /opt/doorglance
install -m 0644 gateway.py configure.py check.py pair.py VERSION /opt/doorglance/
install -m 0755 entrypoint.sh /opt/doorglance/
install -d -m 0750 -o root -g doorglance /etc/doorglance
install -m 0644 doorglance-gateway.service /etc/systemd/system/
cat > /usr/local/sbin/doorglance <<'WRAPPER'
#!/bin/sh
set -eu
if [ "$(id -u)" != 0 ]; then echo "Run this administration command as root." >&2; exit 1; fi
# Use the fixed systemd data directory, not arbitrary inherited environment.
export DOORGLANCE_DATA_DIR=/etc/doorglance DOORGLANCE_LISTEN_PORT=443
if [ "${1:-}" = setup ]; then
  shift
  if systemctl is-active --quiet doorglance-gateway; then echo "Stop the gateway before setup or reconfiguration." >&2; exit 1; fi
  /opt/doorglance/entrypoint.sh setup "$@"
  chgrp doorglance /etc/doorglance/gateway.json /etc/doorglance/gateway.key /etc/doorglance/gateway.crt
  chmod 640 /etc/doorglance/gateway.json /etc/doorglance/gateway.key /etc/doorglance/gateway.crt
  systemctl enable --now doorglance-gateway
else
  exec /opt/doorglance/entrypoint.sh "$@"
fi
WRAPPER
chmod 0755 /usr/local/sbin/doorglance
systemctl daemon-reload
echo "Installed DoorGlance Gateway $(cat VERSION). Configure with: doorglance setup"
echo "Then: doorglance check; doorglance pair"
