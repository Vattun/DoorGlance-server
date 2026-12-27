#!/bin/sh
set -eu
umask 077

# A Proxmox pct enter shell does not necessarily inherit the OCI runtime env.
# Keep the defaults identical to the Dockerfile. The native systemd installer
# explicitly sets /etc/doorglance and port 443 instead.
export DOORGLANCE_DATA_DIR="${DOORGLANCE_DATA_DIR:-${UNIDI_DATA_DIR:-/var/lib/doorglance}}"
export DOORGLANCE_LISTEN_PORT="${DOORGLANCE_LISTEN_PORT:-8443}"
export PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
base="$DOORGLANCE_DATA_DIR"
command="${1:-run}"
script="$(readlink -f "$0")"
cd "$(dirname "$script")"

# A Proxmox administrative shell is root inside the *unprivileged* CT.
# Initialize only the fixed OCI data directory if necessary, then switch to
# the same non-root identity as the Docker image. Never recursively chown data
# or follow a replaced/symlinked mount point. Native systemd setup is separate.
if [ "$(id -u)" = 0 ] && [ "$base" = /var/lib/doorglance ]; then
    if [ "$command" = setup ]; then
        if [ -L "$base" ]; then
            echo "Refusing a symlinked data directory." >&2; exit 1
        fi
        install -d -m 0700 -o 10001 -g 10001 "$base"
    fi
    exec setpriv --reuid=10001 --regid=10001 --clear-groups -- "$script" "$@"
fi

# In OCI/Docker, both setup and the running gateway serialize using a private
# volume lock. The systemd installer controls setup separately and deliberately
# keeps its /etc configuration read-only to the service.
is_oci=false
[ "$base" = /etc/doorglance ] || is_oci=true

ready() {
    [ -s "$base/gateway.json" ] && [ -r "$base/gateway.json" ] &&
    [ -s "$base/gateway.crt" ] && [ -r "$base/gateway.crt" ] &&
    [ -s "$base/gateway.key" ] && [ -r "$base/gateway.key" ]
}

case "$command" in
  run)
    if ! ready; then
        if [ "$is_oci" = false ]; then
            echo "DoorGlance Gateway is not configured. Run setup first." >&2
            exit 1
        fi
        echo "Waiting for private DoorGlance setup; no network listener is running."
        echo "Proxmox: open a private CT shell (pct enter CTID), then run: doorglance setup"
        echo "Docker Compose: docker compose run --rm --no-deps gateway setup"
        trap 'exit 0' TERM INT
        while ! ready; do sleep 1; done
    fi
    if [ "$is_oci" = true ]; then
        # --no-fork keeps the lock in the actual gateway process and allows
        # normal signal delivery. Setup --replace cannot race a live gateway.
        exec flock --no-fork --exclusive "$base/.gateway.lock" python3 gateway.py
    fi
    exec python3 gateway.py ;;
  setup)
    shift
    if [ "$is_oci" = true ]; then
        # getpass must not fall back to echoed input or service log streams.
        # A separate administrator terminal is required, never the main log.
        if [ ! -t 0 ] || [ ! -t 1 ]; then
            echo "Setup requires a private interactive terminal (Proxmox: pct enter CTID)." >&2
            exit 1
        fi
        mkdir -p "$base"
        if ! [ -w "$base" ]; then
            echo "Data volume must be writable by UID/GID 10001." >&2
            exit 1
        fi
        rc=0
        flock --no-fork --exclusive --nonblock --conflict-exit-code 75 "$base/.gateway.lock" \
            python3 configure.py --listen-port "$DOORGLANCE_LISTEN_PORT" "$@" || rc=$?
        if [ "$rc" = 75 ]; then
            echo "Gateway is running or another setup is active. Stop it before reconfiguring." >&2
        fi
        [ "$rc" = 0 ] || exit "$rc"
        echo "Configuration saved. A waiting container will start the gateway automatically."
        echo "Keep WAN forwarding disabled. Run doorglance check after startup."
        printf 'Show private pairing QR now (contains app token)? [y/N] '
        if IFS= read -r answer; then
            case "$answer" in y|Y|yes|YES) python3 pair.py ;; esac
        fi
        echo "To display it again: doorglance pair"
    else
        exec python3 configure.py --listen-port "$DOORGLANCE_LISTEN_PORT" "$@"
    fi ;;
  pair) shift; exec python3 pair.py "$@" ;;
  check) shift; exec python3 check.py "$@" ;;
  version|--version) cat VERSION ;;
  *) echo "Use run, setup, pair, check or version." >&2; exit 2 ;;
esac
