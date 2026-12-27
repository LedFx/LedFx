# Build on the runner's own Python image, so the venv copied into it below was
# made by the same interpreter, and Renovate moves both stages in one PR. (A
# python3.12 uv image here kept 3.12 when Renovate moved the runner to 3.13,
# and the runner then had no ledfx module.)
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS build
# A pinned uv; the Python image has none.
COPY --from=ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af /uv /uvx /usr/local/bin/

ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0
ARG TARGETARCH
WORKDIR /app
RUN --mount=type=cache,id=apt-cache-${TARGETARCH},target=/var/cache/apt,sharing=locked \
    --mount=type=cache,id=apt-lib-${TARGETARCH},target=/var/lib/apt,sharing=locked \
    apt-get update && apt-get install -y cmake g++ gcc libasound2-dev libc6-dev pkg-config portaudio19-dev --no-install-recommends
    # && rm -rf /var/lib/apt/lists/*
COPY uv.lock pyproject.toml /app/
RUN --mount=type=cache,id=uv-cache-${TARGETARCH},target=/root/.cache/uv \
    uv sync --no-install-project --no-editable
COPY . /app
RUN --mount=type=cache,id=uv-cache-${TARGETARCH},target=/root/.cache/uv \
    uv sync --no-editable --extra hue --extra spi

FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS runtime
# LedFx can't tell this image from another container by itself (ledfx/installation.py).
ENV LEDFX_INSTALLATION=docker

FROM runtime AS sendspin
ENV LEDFX_HTTP_ADDRESS_FILE=/home/ledfx/ledfx-config/.http-address
ENV HOME=/home/ledfx PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 LEDFX_SENDSPIN_ONLY=1
# The Launchpad plugin imports RtMidi at startup, even without audio devices.
RUN apt-get update && apt-get install -y --no-install-recommends libasound2 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 1000 ledfx && useradd --uid 1000 --gid 1000 --create-home ledfx \
    && install -d -o ledfx -g ledfx /home/ledfx/ledfx-config
WORKDIR /home/ledfx
COPY --from=build /app/.venv /app/.venv
USER ledfx
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
    CMD python -c "import json,os,urllib.request as req; addr=open(os.environ['LEDFX_HTTP_ADDRESS_FILE']).read(); direct=req.build_opener(req.ProxyHandler({})); exit(not json.load(direct.open(f'http://{addr}/api/info', timeout=4))['features']['sendspin'])"
EXPOSE 8888/tcp
# LedFx handles KeyboardInterrupt for graceful shutdown when running as PID 1.
STOPSIGNAL SIGINT
ENTRYPOINT ["ledfx", "-c", "/home/ledfx/ledfx-config"]

FROM runtime AS runner
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0
ARG TARGETARCH
RUN --mount=type=cache,id=apt-cache-${TARGETARCH},target=/var/cache/apt,sharing=locked \
    --mount=type=cache,id=apt-lib-${TARGETARCH},target=/var/lib/apt,sharing=locked \
    apt-get update && apt-get install -y libasound2 libportaudio2 pulseaudio --no-install-recommends && rm -rf /var/lib/apt/lists/*
ENV HOME="/home/ledfx"
ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONUNBUFFERED=1
ENV PULSE_SERVER="unix:$HOME/.config/pulse/pulseaudio.socket"
ENV PULSE_COOKIE="$HOME/.config/pulse/cookie"
RUN groupadd --gid 1000 ledfx \
  && useradd --uid 1000 --gid 1000 --create-home --home-dir "$HOME" ledfx \
  && usermod -aG audio,pulse,pulse-access ledfx \
  && install -d "$HOME/ledfx-config" \
  && chown -R ledfx:ledfx "$HOME"
# Docker gives a new volume the owner that its folder has in the image: without
# the folder that is root, and LedFx could not write there.
WORKDIR "$HOME"
COPY ./ledfx_docker/pulse /etc/pulse
COPY --chmod=755 --chown=1000:1000 ./ledfx_docker/start.sh $HOME/start.sh
COPY --from=build --chown=1000:1000 /app/.venv /app/.venv
ARG GITHUB_SHA
ARG IS_RELEASE
ENV GITHUB_SHA=$GITHUB_SHA
ENV IS_RELEASE=$IS_RELEASE
USER ledfx
HEALTHCHECK --interval=60s --timeout=3s --start-period=3s --retries=3 \
  CMD pactl info > /dev/null 2>&1 || exit 1
EXPOSE 8888/tcp
ENTRYPOINT ["/home/ledfx/start.sh"]
LABEL org.opencontainers.image.source="https://github.com/LedFx/LedFx"
LABEL org.opencontainers.image.description="LedFx makes your LEDs dance to audio"
#build with "docker build -f ledfx_docker/Dockerfile -t ledfx ."
