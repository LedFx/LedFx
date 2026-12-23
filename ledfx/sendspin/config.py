"""Sendspin configuration schema and constants."""

import logging
import urllib.parse
from collections.abc import Callable, Mapping, Sequence

from ledfx.messages import Message, Told

_LOGGER = logging.getLogger(__name__)

# Default Sendspin server configuration
DEFAULT_SERVER_URL = "ws://192.168.1.12:8927/sendspin"
DEFAULT_CLIENT_NAME = "LedFx"

# Device identification sent in the Sendspin client/hello handshake
PRODUCT_NAME = "LedFx"
MANUFACTURER = "LedFx Developers"

# Buffer capacity advertised to the Sendspin server during ClientHello.
# The server sends audio up to this many bytes ahead of the current play
# position.  ~2 seconds at 48 kHz / 16-bit / stereo (192 000 B/s) gives
# enough headroom for network jitter while keeping latency reasonable.
BUFFER_CAPACITY = 384000


def validate_sendspin_server_url(url: object) -> tuple[bool, Told]:
    """Validate a Sendspin server WebSocket URL.

    Checks:
    - Input must be a string (returns False instead of raising AttributeError)
    - Leading/trailing whitespace is allowed by callers who strip first; this
      function validates the already-stripped value
    - Scheme must be "ws" or "wss"
    - Hostname must be non-empty
    - Port, if present, must be in the valid range 0-65535
    - Path must not contain null bytes or path-traversal sequences
    - No @ after the host: it ends a login with a raw / or ? in it, so what
      looks like the host is the user name

    Returns:
        (True, "")            — URL is valid
        (False, reason_str)   — URL is invalid, reason describes why
    """
    if not isinstance(url, str):
        return False, Message("sendspin_url_not_a_text", "server_url must be a string")

    try:
        parsed = urllib.parse.urlparse(url)
        hostname = parsed.hostname
        port = parsed.port
    except Exception:  # noqa: BLE001
        return False, Message(
            "sendspin_url_not_readable", "server_url could not be parsed"
        )

    if parsed.scheme not in ("ws", "wss"):
        return (
            False,
            Message(
                "sendspin_url_scheme_not_allowed",
                "server_url scheme '{scheme}' is not allowed; must be ws or wss",
                scheme=parsed.scheme,
            ),
        )

    if not hostname:
        return False, Message(
            "sendspin_url_host_missing", "server_url must contain a non-empty hostname"
        )

    if port is not None and not (0 <= port <= 65535):
        return (
            False,
            Message(
                "sendspin_url_port_out_of_range",
                "server_url port {port} is out of range (0-65535)",
                port=port,
            ),
        )

    path = parsed.path
    if "\x00" in path:
        return False, Message(
            "sendspin_url_path_has_nul", "server_url path contains null bytes"
        )
    if ".." in path.split("/"):
        return False, Message(
            "sendspin_url_path_leaves_folder",
            "server_url path contains path-traversal sequence",
        )
    if "@" in parsed.path + parsed.query + parsed.fragment:
        return False, Message(
            "sendspin_url_login_not_escaped",
            "server_url has an @ after its host. In a user name or password, write"
            " / as %2F, ? as %3F, # as %23 and @ as %40",
        )

    return True, ""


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
