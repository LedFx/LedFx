#!/bin/sh
# It announces itself on the interface with the default route, so it gets one. It leads nowhere: the
# network has no way out.
set -eu
ip route add default dev eth0
export HOME=/home/sendspin
exec setpriv --reuid sendspin --regid sendspin --clear-groups --inh-caps=-all --bounding-set=-all \
	sendspin serve --name "Test bed" --allow-unencrypted /music/steady-beat.flac
