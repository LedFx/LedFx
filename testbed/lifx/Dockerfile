# https://github.com/Djelibeybi/lifx-emulator
FROM python:3.14-slim@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76
# Made with "uv pip compile --generate-hashes --python-version 3.14" from lifx-emulator==4.11.0.
COPY requirements.txt /
RUN pip install --no-cache-dir --require-hashes -r /requirements.txt && useradd lifx
USER lifx
# One device, since LedFx asks an address what it is: a strip, and its colours at :8080/api/devices.
CMD ["lifx-emulator", "--bind", "0.0.0.0", "--api", "--api-host", "0.0.0.0", "--no-api-activity", \
	"--color", "0", "--multizone", "1", "--multizone-zones", "24"]
