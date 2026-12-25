FROM python:3.14-slim@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76
# Made with "uv pip compile --generate-hashes --python-version 3.14" from aiosendspin[server]==14.0.0.
COPY requirements.txt /
RUN apt-get update && apt-get install -y --no-install-recommends iproute2 \
	&& rm -rf /var/lib/apt/lists/* && pip install --no-cache-dir --require-hashes -r /requirements.txt \
	&& useradd --create-home sendspin
COPY server.py speaker.py start.sh /
CMD ["/start.sh"]
