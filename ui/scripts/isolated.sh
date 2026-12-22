#!/bin/bash
# isolated.sh <command...>
# Runs a command, and everything it starts, in a network namespace that has only loopback, and
# without a sound server or a desktop. A LedFx started in it can't reach an LED, a broker or
# another host over the network, whatever its config says. A device on a USB or serial port it could:
# scripts/ledfx.ts starts none but with dummies. Linux only; it needs unprivileged user namespaces.
set -eu
if [ -z "${LEDFX_UI_ISOLATED:-}" ]; then
  LEDFX_UI_ISOLATED=1 exec unshare --user --map-root-user --net --mount --pid --fork --mount-proc --kill-child "$0" "$@"
fi
ip link set lo up
[ -d /mnt/wslg ] && mount -t tmpfs none /mnt/wslg
unset PULSE_SERVER WAYLAND_DISPLAY DISPLAY DBUS_SESSION_BUS_ADDRESS
export LEDFX_UI_ISOLATED
exec "$@"
