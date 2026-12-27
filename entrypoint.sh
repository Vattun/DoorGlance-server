#!/bin/sh
set -eu
cd /opt/doorglance
case "${1:-run}" in
  run)
    if [ ! -s "${DOORGLANCE_DATA_DIR:-${UNIDI_DATA_DIR:-/etc/doorglance}}/gateway.json" ]; then
      echo "DoorGlance Gateway is not configured. Run setup first." >&2; exit 1
    fi
    exec python3 gateway.py ;;
  setup) shift; exec python3 configure.py --listen-port "${DOORGLANCE_LISTEN_PORT:-443}" "$@" ;;
  pair) shift; exec python3 pair.py "$@" ;;
  check) shift; exec python3 check.py "$@" ;;
  version|--version) cat VERSION ;;
  *) echo "Use run, setup, pair, check or version." >&2; exit 2 ;;
esac
