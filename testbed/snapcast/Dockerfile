# Snapcast's own server: https://github.com/snapcast/snapcast
FROM debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979
RUN apt-get update && apt-get install -y --no-install-recommends snapserver ffmpeg \
	&& rm -rf /var/lib/apt/lists/* && useradd --create-home snapcast
COPY snapserver.conf /etc/snapserver.conf
USER snapcast
CMD ["snapserver", "--config", "/etc/snapserver.conf"]
