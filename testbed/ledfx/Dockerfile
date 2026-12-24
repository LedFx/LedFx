# What LedFx needs around it. LedFx itself comes from the checkout, and its packages from "uv sync".
FROM python:3.14-slim@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76
COPY --from=ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af /uv /usr/local/bin/
RUN apt-get update && apt-get install -y --no-install-recommends \
	cmake g++ gcc git iproute2 libasound2-dev libasound2-plugins libc6-dev libportaudio2 pkg-config \
	portaudio19-dev pulseaudio pulseaudio-utils \
	&& rm -rf /var/lib/apt/lists/*
RUN useradd --uid 1000 --create-home ledfx
