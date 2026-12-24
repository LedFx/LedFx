# Spotify's own speaker program. Whoever builds this gets it from Spotify, and accepts Spotify's terms:
# it may not be handed on, so never push this image anywhere.
# https://developer.spotify.com/personal/documentation/soloist
FROM debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979
RUN apt-get update && apt-get install -y --no-install-recommends \
	ca-certificates iproute2 libatomic1 libpulse0 socat \
	&& rm -rf /var/lib/apt/lists/*
# There is no address for one version, and each stops working after 90 days. Docker asks at each build
# whether this is still the newest.
ADD https://soloist-builds.spotifycdn.com/soloist_release_x86_64.tar.gz /tmp/soloist.tar.gz
RUN tar -xzf /tmp/soloist.tar.gz -C /usr/local/bin soloist && rm /tmp/soloist.tar.gz \
	&& useradd --uid 1000 --create-home soloist \
	&& install -d -o soloist -g soloist /data
COPY start.sh /
USER soloist
CMD ["/start.sh"]
