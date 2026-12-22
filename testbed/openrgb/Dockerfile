# https://openrgb.org/releases.html. The package for Debian needs a library Debian doesn't have. The
# AppImage has it.
FROM debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979
ADD --checksum=sha256:d556c2273b0ef863dbee7ffdb438304b382add5d685c93c60758b42de3b0268d --chmod=755 \
	https://codeberg.org/OpenRGB/OpenRGB/releases/download/release_1.1/OpenRGB_1.1_x86_64_8e16de2.AppImage \
	/opt/openrgb.AppImage
RUN apt-get update && apt-get install --yes --no-install-recommends libdbus-1-3 libegl1 \
	libfontconfig1 libgl1 libglib2.0-0t64 libharfbuzz0b libopengl0 libusb-1.0-0 \
	&& rm -rf /var/lib/apt/lists/* \
	&& cd /opt && ./openrgb.AppImage --appimage-extract > /dev/null && rm openrgb.AppImage \
	&& chmod -R a+rX squashfs-root && useradd --create-home openrgb
USER openrgb
# It adds its own settings to the file, so it needs a folder it can write to.
COPY --chown=openrgb OpenRGB.json /home/openrgb/config/
CMD ["/opt/squashfs-root/AppRun", "--config", "/home/openrgb/config", "--noautoconnect", \
	"--server", "--server-host", "0.0.0.0"]
