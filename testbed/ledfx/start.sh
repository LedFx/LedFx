#!/bin/bash
# Starts LedFx as a normal user, with a config of its own that goes when the container does.
set -eu
# The network has no way out, and so no route for multicast (sACN, mDNS, Govee) or broadcast (Art-Net).
for range in 224.0.0.0/4 255.255.255.255/32; do ip route add "$range" dev eth0; done

export HOME=/home/ledfx
mkdir -p "$HOME/config"
cp /testbed/config.json "$HOME/config/"
chown -R ledfx: "$HOME"
cd "$HOME"
export PATH="/env/bin:$PATH" PYTHONPATH=/ledfx PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
as_ledfx=(setpriv --reuid ledfx --regid ledfx --clear-groups --inh-caps=-all --bounding-set=-all)

# A sound card without a speaker. LedFx listens to what is played on it, as it does on a computer. Soloist
# plays on it from its own container, so it also takes music over this network.
export XDG_RUNTIME_DIR="$HOME"
"${as_ledfx[@]}" pulseaudio --daemonize --exit-idle-time=-1 --log-target=stderr --log-level=error -n \
	--load="module-native-protocol-unix" \
	--load="module-native-protocol-tcp auth-anonymous=1" \
	--load="module-null-sink sink_name=speaker sink_properties=device.description=Speaker"
"${as_ledfx[@]}" pactl set-default-source speaker.monitor

python /testbed/serial-port.py &

exec "${as_ledfx[@]}" \
	python -m ledfx --verbose --no-tray --host 0.0.0.0 -p 8888 -c "$HOME/config"
