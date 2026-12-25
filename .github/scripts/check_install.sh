#!/usr/bin/env bash
# Install the newest LedFx on PyPI with installer/install.sh, as people do, and
# update it to a wheel: check_install.sh IMAGE FOLDER_WITH_THE_WHEEL
# It runs in a container of a Debian image, with systemd for LedFx's service. Only
# whiptail is a stand-in: it says Yes to questions, and chooses Update in the menu.
set -euo pipefail
image=$1
wheels=$(realpath "$2")
script=$(realpath "$(dirname "$0")/../../installer/install.sh")
container=ledfx-install-$$
log=$(mktemp)

finish () {
  local status=$?
  if [ "$status" != 0 ]; then
    docker logs --tail 30 "$container" || true
    docker exec "$container" journalctl -u ledfx -n 50 --no-pager -o cat || true
    echo "::error::The install script failed on $image."
  fi
  docker rm -f "$container" > /dev/null
  rm "$log"
}
trap finish EXIT

# curl ... | bash, and what it has to say at the end
run_script () {
  docker exec -i -u pi -e USER=pi "$container" bash < "$script" | tee "$log"
  grep -qF "$1" "$log"
}

ask_ledfx () {
  docker exec "$container" curl -sS --fail --retry 10 --retry-delay 3 --retry-connrefused "$@"
}

docker run -d --name "$container" -e container=docker \
  --cap-add SYS_ADMIN --security-opt apparmor=unconfined --security-opt writable-cgroups=true \
  --tmpfs /run --tmpfs /run/lock --tmpfs /tmp:exec -v "$wheels:/wheels:ro" "$image" \
  sh -c 'apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    ca-certificates curl dbus iproute2 python3 sudo systemd systemd-sysv && exec /sbin/init'
for _ in {1..60}; do
  sleep 3
  state=$(docker exec "$container" systemctl is-system-running 2> /dev/null) || true
  if [[ "$state" == running || "$state" == degraded ]]; then
    break
  fi
done
docker exec -i "$container" sh -e << 'EOF'
useradd --create-home pi
echo 'pi ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/pi
printf '#!/bin/sh\ncase "$*" in *--menu*) echo Update >&2 ;; esac\n' > /usr/local/bin/whiptail
chmod +x /usr/local/bin/whiptail
EOF

echo "::group::New installation"
run_script "LedFx is now running."
ask_ledfx http://localhost:8888/api/devices --json \
  '{"type": "e131", "config": {"name": "Shelf", "ip_address": "127.0.0.1", "pixel_count": 50}}'
echo "::endgroup::"

echo "::group::Update to this wheel"
# Not only offered to pip: main's version can be lower than the one on PyPI.
docker exec -i "$container" sh -e << 'EOF'
echo "ledfx @ file://$(echo /wheels/ledfx-*.whl)" > /etc/wheel.txt
printf '[global]\nconstraint = /etc/wheel.txt\n' > /etc/pip.conf
EOF
run_script "All Updated, enjoy LedFx!"
grep -q "^Processing .*/wheels/ledfx-" "$log"
ask_ledfx http://localhost:8888/api/devices | grep -F '"Shelf"'
echo "::endgroup::"
