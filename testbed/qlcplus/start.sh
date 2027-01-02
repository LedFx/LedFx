#!/bin/sh
# Sends its Art-Net and OSC to LedFx only, not to every light: it broadcasts by default, and wants an
# address where the project has LedFx's name.
set -eu
address=$(getent ahostsv4 ledfx | awk 'NR == 1 { print $1 }')
sed "s/outputIP=\"ledfx\"/outputIP=\"${address:?LedFx has no address}\"/" /project.qxw >/tmp/project.qxw
# It draws its window with OpenGL, so it gets a screen that nobody sees.
exec xvfb-run --auto-servernum --server-args='-screen 0 1280x800x24' \
	qlcplus5 --nowm --no3d --web /tmp/project.qxw
