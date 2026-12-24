#!/bin/sh
# Starts Soloist with your key. The key and the session that pairing leaves are in /data only.
set -eu
soloist setup-api-key --data-dir /data </run/secrets/soloist_api_key

if [ "${1:-}" = --pair ]; then
	echo 'Now choose "LedFx" from the devices in your Spotify app. This ends by itself.'
	exec soloist --device-name LedFx --data-dir /data --pair
fi

# Its WebSocket asks nobody who they are. So it listens where LedFx is, and not on the way out.
ledfx=$(getent ahostsv4 ledfx | awk 'NR == 1 { print $1 }')
here=$(ip -o route get "$ledfx" | sed 's/.* src \([0-9.]*\).*/\1/')
# The music goes to the sound card that LedFx listens to.
export PULSE_SERVER="tcp:$ledfx:4713"
exec soloist --device-name LedFx --data-dir /data --ws "$here:9090"
