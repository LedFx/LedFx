"""Sendspin configuration schema and constants."""

import logging
import urllib.parse
from collections.abc import Callable, Mapping, Sequence

from ledfx.messages import BadValue, Message

_LOGGER = logging.getLogger(__name__)

# Default Sendspin server configuration
DEFAULT_SERVER_URL = "ws://192.168.1.12:8927/sendspin"
DEFAULT_CLIENT_NAME = "LedFx"

# Device identification sent in the Sendspin client/hello handshake
PRODUCT_NAME = "LedFx"
MANUFACTURER = "LedFx Developers"

# How many bytes of audio the server may send ahead of what plays: 4 seconds of
# plain sound at 48 kHz, 16 bits and one channel (96 000 B/s), or more of FLAC.
BUFFER_CAPACITY = 384000


def wrong_with_server_url(url: object) -> BadValue | None:
    """Why url can't be the WebSocket URL of a Sendspin server, or None if it can.
    str() of it is what API v1 answers.

    Checks:
    - Input must be a string
    - Leading/trailing whitespace is allowed by callers who strip first; this
      function validates the already-stripped value
    - Scheme must be "ws" or "wss"
    - Hostname must be non-empty
    - Port, if present, must be in the valid range 0-65535
    - Path must not contain null bytes or path-traversal sequences
    - No @ after the host: it ends a login with a raw / or ? in it, so what
      looks like the host is the user name
    """
    if not isinstance(url, str):
        return BadValue(
            Message("sendspin_url_not_a_text", "server_url must be a string")
        )

    try:
        parsed = urllib.parse.urlparse(url)
        hostname = parsed.hostname
        port = parsed.port
    except Exception:  # noqa: BLE001
        return BadValue(
            Message("sendspin_url_not_readable", "server_url could not be parsed")
        )

    if parsed.scheme not in ("ws", "wss"):
        return BadValue(
            Message(
                "sendspin_url_scheme_not_allowed",
                "The address must start with ws:// or wss://, as in "
                "ws://music.local:8927/sendspin.",
            ),
            v1_text=f"server_url scheme '{parsed.scheme}' is not allowed; must be ws or wss",
        )

    if not hostname:
        return BadValue(
            Message(
                "sendspin_url_host_missing",
                "server_url must contain a non-empty hostname",
            )
        )

    if port is not None and not (0 <= port <= 65535):
        return BadValue(
            Message(
                "sendspin_url_port_out_of_range",
                "server_url port {port} is out of range (0-65535)",
                port=port,
            )
        )

    path = parsed.path
    if "\x00" in path:
        return BadValue(
            Message("sendspin_url_path_has_nul", "server_url path contains null bytes")
        )
    if ".." in path.split("/"):
        return BadValue(
            Message(
                "sendspin_url_path_leaves_folder",
                "server_url path contains path-traversal sequence",
            )
        )
    if "@" in parsed.path + parsed.query + parsed.fragment:
        return BadValue(
            Message(
                "sendspin_url_login_not_escaped",
                "server_url has an @ after its host. In a user name or password, write"
                " / as %2F, ? as %3F, # as %23 and @ as %40",
            )
        )

    return None


def is_always_on(
    device_idx: object,
    query_devices: Callable[[], Sequence[Mapping[str, object]]],
    query_hostapis: Callable[[], Sequence[Mapping[str, object]]],
) -> bool:
    """Check if the audio device at device_idx is a Sendspin device.

    Args:
        device_idx: The audio device index to check.
        query_devices: Callable returning the full device tuple.
        query_hostapis: Callable returning the host API tuple.

    Returns:
        True if the device is a Sendspin server.
    """
    if not isinstance(device_idx, int) or device_idx < 0:
        return False
    try:
        devices = query_devices()
        hostapis = query_hostapis()
        if device_idx >= len(devices):
            return False
        hostapi_index = devices[device_idx].get("hostapi")
        if not isinstance(hostapi_index, int) or not 0 <= hostapi_index < len(hostapis):
            return False
        hostapi_name = hostapis[hostapi_index].get("name")
        return hostapi_name == "SENDSPIN"
    except Exception as exc:  # noqa: BLE001
        _LOGGER.debug(
            "is_always_on: exception checking device %s: %s",
            device_idx,
            exc,
        )
        return False
