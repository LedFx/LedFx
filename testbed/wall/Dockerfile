# Only what the wall needs: its code is mounted at /srv/wall, so a restart is enough after a change.
FROM node:26-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33
WORKDIR /srv
COPY package.json package-lock.json ./
COPY wall/package.json wall/
RUN npm ci --workspace wall --omit=dev --no-audit --no-fund
# For the Hue bridge: a certificate as it has, that nobody trusts, and an end for its encrypted stream.
RUN apk add --no-cache openssl && mkdir bridge \
	&& openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj /CN=wall \
		-keyout bridge/key.pem -out bridge/cert.pem && chmod 644 bridge/key.pem
CMD ["node", "/srv/wall/main.ts"]
