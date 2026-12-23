"""Snapcast configuration checks and constants."""

import ipaddress
from collections.abc import Mapping

from ledfx.errors import told_in
from ledfx.messages import BadValue, Message, Told

DEFAULT_PORT = 1704
DEFAULT_CLIENT_NAME = "LedFx"

# Device names in the audio device list are "SNAPCAST: <server id>"
HOSTAPI_NAME = "SNAPCAST"


def _is_ipv6(host: str) -> bool:
    try:
        ipaddress.IPv6Address(host)
    except ValueError:
        return False
    return True


_NO_CLIENT_NAME = Message(
    "snapcast_client_name_missing", "client_name must be a non-empty string"
)


def checked_host(host: str) -> str:
    """host as LedFx connects to it: without spaces around it, or the [] that a
    URL puts around an IPv6 address. Raises ValueError, whose text is for the
    user, when it can't be a snapserver's host."""
    host = host.strip()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if not host:
        raise BadValue(Message("snapcast_host_missing", "host must not be empty"))
    if "://" in host:
        raise BadValue(
            Message(
                "snapcast_host_is_url",
                "host must be a hostname or IP address, not a URL",
            )
        )
    if any(ch.isspace() for ch in host) or "\x00" in host or "/" in host:
        raise BadValue(
            Message(
                "snapcast_host_has_wrong_characters", "host contains invalid characters"
            )
        )
    if ":" in host and not _is_ipv6(host):
        raise BadValue(
            Message(
                "snapcast_host_has_port", "host must not contain a port; set it as port"
            )
        )
    return host


def checked_client_name(client_name: str) -> str:
    """client_name without spaces around it. Raises ValueError when nothing is
    left."""
    client_name = client_name.strip()
    if not client_name:
        raise BadValue(_NO_CLIENT_NAME)
    return client_name


def validate_snapcast_port(port: object) -> tuple[bool, str]:
    if isinstance(port, bool) or not isinstance(port, int):
        return False, "port must be an integer"
    if not 1 <= port <= 65535:
        return False, f"port {port} is out of range (1-65535)"
    return True, ""


def build_server_config(
    data: Mapping[str, object], existing: Mapping[str, object] | None = None
) -> tuple[dict[str, object] | None, Told]:
    """Validate API input and merge it into a server config entry.

    Args:
        data: Fields supplied by the client (host, port, client_name).
        existing: The current entry when updating; None when creating, in
            which case ``host`` is required.

    Returns:
        (entry, "") on success, or (None, reason) if the input is invalid.
    """
    entry: dict[str, object] = dict(existing) if existing else {}
    if existing is None:
        if "host" not in data:
            return None, "Required key not provided: 'host'"
        entry = {"port": DEFAULT_PORT, "client_name": DEFAULT_CLIENT_NAME}

    if "host" in data:
        host = data["host"]
        if not isinstance(host, str):
            return None, "host must be a string"
        try:
            entry["host"] = checked_host(host)
        except ValueError as err:
            return None, told_in(err)

    if "port" in data:
        valid, reason = validate_snapcast_port(data["port"])
        if not valid:
            return None, reason
        entry["port"] = data["port"]

    if "client_name" in data:
        client_name = data["client_name"]
        if not isinstance(client_name, str):
            return None, _NO_CLIENT_NAME
        try:
            entry["client_name"] = checked_client_name(client_name)
        except ValueError as err:
            return None, told_in(err)

    return entry, ""
