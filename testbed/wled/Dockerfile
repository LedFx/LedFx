# WLED's own firmware on an emulated ESP32. The branch that can run in QEMU isn't merged:
# https://github.com/MoonModules/WLED-MM/pull/303
FROM node:22-bookworm-slim@sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e AS firmware
RUN apt-get update && apt-get install --yes --no-install-recommends ca-certificates git python3-venv
WORKDIR /src
RUN git init --quiet && git fetch --quiet --depth 1 https://github.com/MoonModules/WLED-MM 3ff7128208efef03b1f48753ba4412942a1c9635 \
	&& git checkout --quiet FETCH_HEAD
RUN npm ci && npm run build && python3 -m venv /pio && /pio/bin/pip install -r requirements.txt
RUN /pio/bin/pio run --jobs 4 --environment esp32_16MB_QEMU_debug
# The flash as it leaves the workshop, with an empty file system.
RUN cp /root/.platformio/packages/tool-mklittlefs/mklittlefs /
RUN build=.pio/build/esp32_16MB_QEMU_debug && head -c 16M /dev/zero | tr '\0' '\377' > /flash.bin \
	&& put() { dd if="$1" of=/flash.bin bs=4096 seek=$(($2 / 4096)) conv=notrunc status=none; } \
	&& put $build/bootloader.bin 0x1000 && put $build/partitions.bin 0x8000 \
	&& put $build/firmware.bin 0x10000

FROM debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979
RUN apt-get update && apt-get install --yes --no-install-recommends ca-certificates curl dnsmasq-base \
	iproute2 libgcrypt20 libglib2.0-0t64 libpixman-1-0 libsdl2-2.0-0 libslirp0 xz-utils \
	&& rm -rf /var/lib/apt/lists/*
# https://github.com/espressif/qemu/releases
RUN curl -sfLo /qemu.tar.xz https://github.com/espressif/qemu/releases/download/esp-develop-9.2.2-20250817/qemu-xtensa-softmmu-esp_develop_9.2.2_20250817-x86_64-linux-gnu.tar.xz \
	&& echo "588bfaccd0f929650655d10a580f020c6ba9c131712d8fa519280081b8d126eb  /qemu.tar.xz" | sha256sum --check --quiet \
	&& tar --extract --file /qemu.tar.xz --directory /opt && rm /qemu.tar.xz
COPY --from=firmware /flash.bin /mklittlefs /
COPY start.sh /
CMD ["/start.sh"]
