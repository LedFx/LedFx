# What LedFx needs around it. LedFx itself comes from the checkout, and its packages from "uv sync".
FROM python:3.14-slim@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76
COPY --from=ghcr.io/astral-sh/uv:0.12.13@sha256:b485bd65cc2cf1c9a93b3554012c9c3778cf7b1b5fd3d3096ce9e1226c97e1e6 /uv /usr/local/bin/
RUN apt-get update && apt-get install -y --no-install-recommends \
	cmake g++ gcc git iproute2 libasound2-dev libasound2-plugins libc6-dev libportaudio2 pkg-config \
	portaudio19-dev pulseaudio pulseaudio-utils \
	&& rm -rf /var/lib/apt/lists/*
RUN useradd --uid 1000 --create-home ledfx
