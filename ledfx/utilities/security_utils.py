"""
Security utilities for LedFx.

This module provides security-related functions for path validation,
SSRF protection, and file type validation. These functions are used
across assets.py, utils.py, and API endpoints to ensure consistent
security controls.
"""

import http.client
import ipaddress
import logging
import mimetypes
import os
import re
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Generator
from contextlib import contextmanager
from functools import cache, partial
from time import monotonic
from typing import IO

import certifi
from PIL import Image
from PIL.JpegImagePlugin import JpegImageFile
from typing_extensions import Buffer, override

from ledfx.messages import BadValue, Message
from ledfx.name_lookup import look_up_blocking

_LOGGER = logging.getLogger(__name__)


# The drive of a Windows path, which looks like the scheme of a URL.
_DRIVE = re.compile(r"[A-Za-z]:[\\/]")


# The paths of a WebSocket server that hold no key: Sendspin's usual one, and none.
_USUAL_WS_PATHS = frozenset({"", "/", "/sendspin", "/sendspin/"})


def url_for_log(location: str) -> str:
    """A URL without its login, parameters, query and fragment, which can hold
    an access token. That of a WebSocket server (ws or wss) keeps only a path that
    is a usual one. A path is returned as it is, but for what would be a login
    or query if it were a URL without its scheme.

    An @ after the host can end a login too, as people mistype addresses, so
    what stands before it goes as well. What is percent-encoded, up to twice, is
    cut the same way."""
    shown = text = _without_login_and_query(location)
    for _ in range(2):
        decoded = urllib.parse.unquote(text)
        text = _without_login_and_query(decoded)
        if text != decoded:
            shown = text
    return shown


def _without_login_and_query(location: str) -> str:
    text = location.strip()
    try:
        parsed = urllib.parse.urlsplit(text)
        _ = parsed.port  # raises for a port that isn't one
    except ValueError:
        return "<url>"
    before_at = text.rpartition("@")[0]
    login_without_scheme = ":" in before_at and not _DRIVE.match(text)
    if not parsed.netloc and len(parsed.scheme) < 2 and not login_without_scheme:
        return _path_for_log(location)
    path, _, parameters = parsed.path.partition(";")
    if "@" in parameters + parsed.query + parsed.fragment:
        return "<url>"  # the end of a login, or a part of a token
    is_websocket = parsed.scheme in ("ws", "wss")
    if "@" in path:
        start = f"{parsed.scheme}://" if parsed.netloc else ""
        host, slash, rest = path.rpartition("@")[2].partition("/")
        path = _ws_path_for_log(slash + rest) if is_websocket else slash + rest
        return f"{start}<...>{host}{path}"
    host = parsed.netloc.rpartition("@")[2].partition(";")[0]
    if is_websocket:
        path = _ws_path_for_log(path)
    return urllib.parse.urlunsplit((parsed.scheme, host, path, "", ""))


def _ws_path_for_log(path: str) -> str:
    return path if path in _USUAL_WS_PATHS else "/<...>"


# Letters of any language, as in "küche.local".
_HOST_NAME = re.compile(r"[\w.-]+")
# An IPv6 address in a URL, with or without a port.
_IN_BRACKETS = re.compile(r"\[([^\]]+)\](?::[0-9]+)?")


def _ip_address(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """text as an IP address, or None. Python takes any text as the scope of an
    IPv6 address, as in "fe80::1%eth0?token=x": it must be the name of a network
    interface."""
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return None
    scope = getattr(address, "scope_id", None)
    if scope is not None and not _HOST_NAME.fullmatch(scope):
        return None
    return address


def is_host(address: str) -> bool:
    """Whether address is a host name or an IP address, and nothing else."""
    if _ip_address(address) is not None:
        return True
    try:
        address.encode("idna")  # raises for a part that is empty or too long
    except UnicodeError:
        return False
    return _HOST_NAME.fullmatch(address) is not None


def host_for_people(address: str) -> str | None:
    """The host in an address that someone typed for a service, which may be a
    whole URL with a login. None when what looks like the host may be a part of
    the login, as in "me:secret"."""
    text = address.strip()
    if (ip_address := _ip_address(text)) is not None:
        return str(ip_address)
    try:
        parsed = urllib.parse.urlsplit(text if "://" in text else f"//{text}")
    except ValueError:
        return None
    if "@" in parsed.path + parsed.query + parsed.fragment:
        return None  # a login with a raw / ? or # in it
    after_login = parsed.netloc.rpartition("@")[2]
    in_brackets = _IN_BRACKETS.fullmatch(after_login)
    if in_brackets:
        ip_address = _ip_address(in_brackets[1])
        return None if ip_address is None else str(ip_address)
    host, _, port = after_login.partition(":")
    if port and not re.fullmatch("[0-9]+", port):
        return None
    return host if _HOST_NAME.fullmatch(host) else None


def address_without_login(address: str) -> str:
    """address as it is when no login or token can be in it: a host, with a
    port or the scheme of a service maybe. Else the host in it: "" when host_for_people can't
    tell it from a login."""
    if is_host(address.strip()):
        return address
    host = host_for_people(address)
    if host is None:
        return ""
    text = address.strip()
    parsed = urllib.parse.urlsplit(text if "://" in text else f"//{text}")
    has_more = "@" in text or parsed.path not in ("", "/") or parsed.query
    # A token can be written as a scheme too.
    odd_scheme = "://" in text and parsed.scheme.lower() not in _SCHEMES
    return host if has_more or parsed.fragment or odd_scheme else address


# The schemes of the services that LedFx connects to by an address.
_SCHEMES = frozenset({"mqtt", "mqtts", "ws", "wss", "tcp"})


def ws_url_without_login(url: str) -> str:
    """A WebSocket URL (ws or wss) without its login, query and fragment,
    which can hold a token. A token in the path or in its ;parameters stays:
    it is for who sees and changes the address in LedFx, not for a file or the
    log (ws_url_without_secrets, url_for_log). "" when it is no such URL with a
    host, or when the scope of an IPv6 address in it is no interface name."""
    text = url.strip()
    try:
        parsed = urllib.parse.urlsplit(text)
        _ = parsed.port  # raises for a port that isn't one
    except ValueError:
        return ""
    if parsed.scheme not in ("ws", "wss") or not parsed.netloc:
        return ""
    if "@" in parsed.path + parsed.query + parsed.fragment:
        return ""  # a login with a raw / ? or # in it
    host = parsed.netloc.rpartition("@")[2]
    if host.startswith("["):
        in_brackets = _IN_BRACKETS.fullmatch(host)
        if in_brackets is None or _ip_address(in_brackets[1]) is None:
            return ""
    return urllib.parse.urlunsplit((parsed.scheme, host, parsed.path, "", ""))


def ws_url_has_login_or_token(url: str) -> bool:
    """Whether ws_url_without_login takes a login, a query or a fragment out
    of url, or all of it. A scheme in capitals or an empty ? is no secret."""
    if not ws_url_without_login(url):
        return bool(url.strip())
    parsed = urllib.parse.urlsplit(url.strip())
    return "@" in parsed.netloc or bool(parsed.query) or bool(parsed.fragment)


def ws_url_without_secrets(url: str) -> str:
    """url as it is when it can hold no secret. Else ws_url_without_login, and
    without its path when that isn't a usual one: it can hold a token too."""
    shown = ws_url_without_login(url)
    parsed = urllib.parse.urlsplit(shown)
    if parsed.path not in _USUAL_WS_PATHS:
        return parsed._replace(path="").geturl()
    return shown if ws_url_has_login_or_token(url) else url


def _path_for_log(path: str) -> str:
    before_query, _, query = path.partition("?")
    if "=" in query:
        path = before_query
    first, slash, rest = path.partition("/")
    if slash and "@" in first:
        return f"<...>{first.rpartition('@')[2]}/{rest}"
    return path


# From the // of a URL to the next one in its path, or to a space. A ws or wss URL
# always goes to the space: a key can follow a // in its path.
_FROM_THE_SLASHES = re.compile(
    r"(?i:(?<=ws:)|(?<=wss:))//\S*|//+(?:(?!//)[^\s?#;])*(?:[?#;]\S*)?"
)
_CLOSING = "\"'`<>()[]{},.:;!"


def without_url_secrets(text: str) -> str:
    """text without the login, parameters, query and fragment of each URL in it,
    and without the path of a ws or wss URL that isn't a usual one. For a finished
    text of whatever origin: libraries log URLs, and quote them in their errors.

    It is a second net, and not complete. It misses a URL that is escaped or
    percent-encoded, and a login or query with a raw space in it. A key in the
    path of an http URL stays too, as in those of a Hue bridge and a Nanoleaf. So
    LedFx never logs those, passes its own through url_for_log, and keeps urllib3, which
    logs each path at DEBUG, at WARNING (setup_logging)."""
    return _FROM_THE_SLASHES.sub(_without_secrets, text) if "//" in text else text


def _without_secrets(url: re.Match[str]) -> str:
    text = url[0]
    shown = re.split("[?#;]", text, maxsplit=1)[0]
    hidden = text[len(shown) :]
    after_slashes = shown.lstrip("/")
    slashes = shown[: len(shown) - len(after_slashes)]
    authority, slash, path = after_slashes.partition("/")
    host = authority.rpartition("@")[2]
    if not slash and "@" in hidden.partition("/")[0]:
        host = "<...>"  # the end of a login, or a part of a token
    if ":" in authority and "@" not in authority and "@" in path:
        # What looks like the port may be the start of a password with a / in it.
        after_login, slash, path = path.rpartition("@")[2].partition("/")
        host = f"<...>{after_login}"
    # A quote or bracket can be a part of the query, so all of it goes up to the
    # space, but for the ones that close it.
    closing = hidden[len(hidden.rstrip(_CLOSING)) :]
    scheme = url.string[max(0, url.start() - len("wss:")) : url.start()].lower()
    if scheme.endswith(("ws:", "wss:")):
        path_alone = path if hidden else path.rstrip(_CLOSING)
        if path_alone and f"/{path_alone}" not in _USUAL_WS_PATHS:
            path = f"<...>{path[len(path_alone) :]}"
    return f"{slashes}{host}{slash}{path}{closing}"


def error_for_log(error: Exception) -> str:
    """An error's text, without the file it is about: that can be a mistyped URL,
    and url_for_log names it. Only its type when the text quotes a part of a URL
    that can't be told from other text."""
    if isinstance(error, http.client.InvalidURL):
        return type(error).__name__
    if isinstance(error, OSError) and error.filename and error.strerror:
        return error.strerror
    return str(error)


# =============================================================================
# Image File Type Constants
# =============================================================================

ALLOWED_IMAGE_EXTENSIONS = {
    ".gif",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".bmp",
    ".tiff",
    ".tif",
    ".ico",
}

ALLOWED_MIME_TYPES = {
    "image/gif",
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/bmp",
    "image/tiff",
    "image/x-icon",
    "image/vnd.microsoft.icon",  # what Python calls it
}

ALLOWED_PIL_FORMATS = {
    "GIF",
    "PNG",
    "JPEG",
    "WEBP",
    "BMP",
    "TIFF",
    "ICO",
    "PPM",
    "PGM",
    "PBM",
}

# =============================================================================
# Image Size Limits
# =============================================================================

MAX_IMAGE_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_IMAGE_PIXELS = 4096 * 4096  # Prevent decompression bombs
# Animated images: every consumer (gif frames API, animated thumbnails,
# GIF effects) decodes every frame, so cap the work as well as one frame.
# Bundled animations peak at 281 frames and ~22M total pixels.
MAX_IMAGE_FRAMES = 1000
MAX_ANIMATION_PIXELS = 16 * MAX_IMAGE_PIXELS  # ~268M: 1000 x 512x512, 128 x 1080p
# A progressive JPEG is stored as passes over the whole picture, its scans, and each
# one takes time to decode, however few bytes it has. Programs write 10 as a rule, and
# 18 for a CMYK picture.
MAX_JPEG_SCANS = 30
DOWNLOAD_TIMEOUT = 30  # seconds
# What a download may read besides the file: headers, the framing of its chunks
# and the bodies of redirects.
DOWNLOAD_OVERHEAD_BYTES = 1024 * 1024

# =============================================================================
# SSRF Protection
# =============================================================================

# Blocked IP ranges for SSRF protection
# Networks always blocked regardless of context
ALWAYS_BLOCKED_IP_NETWORKS = [
    # IPv4 Loopback
    ipaddress.ip_network("127.0.0.0/8"),
    # IPv4 Link-local
    ipaddress.ip_network("169.254.0.0/16"),
    # IPv4 Reserved ranges
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("240.0.0.0/4"),
    # IPv4 Multicast
    ipaddress.ip_network("224.0.0.0/4"),
    # IPv6 Loopback
    ipaddress.ip_network("::1/128"),
    # IPv6 Unspecified
    ipaddress.ip_network("::/128"),
    # IPv6 Link-local
    ipaddress.ip_network("fe80::/10"),
    # IPv6 Multicast
    ipaddress.ip_network("ff00::/8"),
    # Obsolete IPv6 transition mechanisms that embed an IPv4 destination
    # (GHSA-pc6c-8c73-p6p2); embedded addresses are also checked below.
    ipaddress.ip_network("2002::/16"),  # 6to4 (RFC 3056)
    ipaddress.ip_network("2001::/32"),  # Teredo (RFC 4380)
    ipaddress.ip_network("::/96"),  # IPv4-compatible (RFC 4291, deprecated)
    # NAT64 local-use (RFC 8215): operator-chosen prefix length, so the IPv4
    # position is not fixed; block the range rather than guess.
    ipaddress.ip_network("64:ff9b:1::/48"),
]

# Private networks blocked by default but allowed with allow_private=True
PRIVATE_IP_NETWORKS = [
    # IPv4 Private networks
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    # Carrier-grade NAT / shared address space (RFC 6598), e.g. Tailscale
    ipaddress.ip_network("100.64.0.0/10"),
    # IPv6 Private/ULA
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fd00::/8"),
]

BLOCKED_IP_NETWORKS = ALWAYS_BLOCKED_IP_NETWORKS + PRIVATE_IP_NETWORKS

# Cloud metadata endpoints (commonly targeted in SSRF attacks)
BLOCKED_HOSTNAMES = [
    "169.254.169.254",  # AWS, Azure, GCP metadata
    "metadata.google.internal",  # GCP
    "169.254.170.2",  # AWS ECS metadata
]


# =============================================================================
# Path Security Functions
# =============================================================================


def resolve_safe_path_in_directory(
    root_dir: str,
    relative_path: str,
    create_dirs: bool = False,
    directory_name: str = "directory",
) -> tuple[bool, str | None, str | None]:
    """
    Resolve and validate a path within a root directory.

    Provides security protection against path traversal, absolute paths, and symlink escapes.

    Args:
        root_dir: Root directory to constrain paths within
        relative_path: User-provided relative path
        create_dirs: If True, create parent directories if they don't exist
        directory_name: Name of directory type for error messages

    Returns:
        tuple: (is_valid, absolute_path, error_message)
    """
    if not relative_path:
        return False, None, "Empty path provided"

    # Normalize path separators and strip whitespace
    relative_path = relative_path.strip().replace("\\", "/")

    # Reject absolute paths (including leading slashes and protocol schemes)
    if (
        os.path.isabs(relative_path)
        or relative_path.startswith("/")
        or "://" in relative_path
    ):
        return False, None, "Absolute paths are not allowed"

    try:
        # Join with root directory and resolve to absolute path
        # This handles normalization and resolves any ../ components
        candidate_path = os.path.join(root_dir, relative_path)
        resolved_path = os.path.abspath(os.path.realpath(candidate_path))
        normalized_root = os.path.abspath(os.path.realpath(root_dir))

        # Ensure the resolved path is still within the root directory
        # Use commonpath to verify containment (works across platforms)
        try:
            common = os.path.commonpath([resolved_path, normalized_root])
            if common != normalized_root:
                return (
                    False,
                    None,
                    f"Path escapes {directory_name} directory (path traversal blocked)",
                )
        except ValueError:
            # Different drives on Windows or other path incompatibility
            return (
                False,
                None,
                f"Path is outside {directory_name} directory (different drive/root)",
            )

        # Create parent directories if requested
        if create_dirs:
            parent_dir = os.path.dirname(resolved_path)
            if not os.path.exists(parent_dir):
                try:
                    os.makedirs(parent_dir, exist_ok=True)
                    _LOGGER.debug(
                        "Created %s subdirectory: %s",
                        directory_name,
                        parent_dir,
                    )
                except OSError as e:
                    return (
                        False,
                        None,
                        f"Failed to create parent directories: {e.strerror}",
                    )

        return True, resolved_path, None

    except (ValueError, OSError) as e:
        _LOGGER.warning(
            "Path resolution failed for '%s': %s",
            url_for_log(relative_path),
            error_for_log(e),
        )
        return False, None, f"Invalid path: {e}"


def validate_local_path(
    file_path: str, allowed_directories: list[str]
) -> tuple[bool, str | None]:
    """
    Validate that local file path is within allowed directories (path traversal protection).

    Args:
        file_path: Local file path to validate
        allowed_directories: List of absolute paths to allowed directories

    Returns:
        tuple: (is_valid, validated_path) where validated_path is the absolute normalized path
               or None if validation failed
    """
    if not allowed_directories:
        _LOGGER.warning("No allowed directories configured for path validation")
        return False, None

    try:
        # Resolve to absolute path and normalize
        abs_path = os.path.abspath(os.path.realpath(file_path))

        # Check if file is within any allowed directory
        for allowed_dir in allowed_directories:
            abs_allowed = os.path.abspath(os.path.realpath(allowed_dir))

            try:
                common = os.path.commonpath([abs_path, abs_allowed])
                if common == abs_allowed:
                    return True, abs_path
            except ValueError:
                # Different drives on Windows, continue checking other directories
                continue

        _LOGGER.warning(
            "Path traversal attempt blocked: %s is outside allowed directories",
            url_for_log(file_path),
        )
        return False, None

    except (ValueError, OSError) as e:
        _LOGGER.warning(
            "Invalid path rejected: %s : %s", url_for_log(file_path), error_for_log(e)
        )
        return False, None


# =============================================================================
# SSRF Protection Functions
# =============================================================================


# NAT64 well-known prefix (RFC 6052): the last 32 bits are the IPv4
# destination. Checked via the embedded address rather than blocked outright,
# so DNS64 networks can still reach public hosts.
_NAT64_WELL_KNOWN = ipaddress.ip_network("64:ff9b::/96")


def _ip_and_embedded_ipv4(
    ip_str: str,
) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """Parse an IP and add any IPv4 destination embedded in an IPv6 address.

    ipaddress never compares across families, so without this e.g.
    ::ffff:127.0.0.1 or 64:ff9b::a9fe:a9fe slips past the IPv4 blocks.
    """
    ip = ipaddress.ip_address(ip_str)
    candidates: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = [ip]
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            candidates.append(ip.ipv4_mapped)
        if ip.sixtofour is not None:
            candidates.append(ip.sixtofour)
        if ip.teredo is not None:
            candidates.extend(ip.teredo)
        if ip in _NAT64_WELL_KNOWN or ip in ipaddress.ip_network("::/96"):
            candidates.append(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    return candidates


# The host, in lower case, and the port of a server whose address the user entered in
# LedFx's settings. It may be anywhere, also on LedFx's computer. Only it, though: what
# it redirects to is checked as any other address.
Server = tuple[str, int]


def _is_in_networks(
    ip_str: str,
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    return any(
        ip in network for ip in _ip_and_embedded_ipv4(ip_str) for network in networks
    )


def is_blocked_ip(ip_str: str) -> bool:
    """
    Check if an IP address is in the blocklist.

    Args:
        ip_str: IP address string to check

    Returns:
        bool: True if IP is blocked
    """
    try:
        return _is_in_networks(ip_str, BLOCKED_IP_NETWORKS)
    except ValueError:
        # Invalid IP address
        return True


def validate_url_safety(
    url: str, allow_private: bool = False, own_server: Server | None = None
) -> tuple[bool, str]:
    """
    Validate URL for SSRF protection by checking scheme, hostname, and resolved IP.

    Args:
        url: URL to validate
        allow_private: If True, allow private/LAN IP addresses (e.g. for
            fetching artwork from local media servers like Music Assistant).
            Loopback, link-local, and other dangerous ranges remain blocked.
        own_server: See Server.

    Returns:
        tuple: (is_safe, error_message)
    """
    try:
        parsed = urllib.parse.urlparse(url)

        # Only allow HTTP/HTTPS
        if parsed.scheme not in ("http", "https"):
            return False, f"Protocol '{parsed.scheme}' not allowed"

        hostname = parsed.hostname
        if not hostname:
            return False, "No hostname found in URL"

        # Check against blocked hostname list
        if hostname.lower() in BLOCKED_HOSTNAMES:
            return False, f"Hostname '{hostname}' is blocked"

        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if (hostname, port) == own_server:
            return True, ""

        # Resolve hostname to IP addresses
        try:
            addr_info = look_up_blocking(
                hostname,
                port,
                socket.AF_UNSPEC,
                socket.SOCK_STREAM,
            )
        except OSError as e:
            return False, f"Failed to resolve hostname '{hostname}': {e}"

        # Select which networks to block based on context
        blocked_networks = (
            ALWAYS_BLOCKED_IP_NETWORKS if allow_private else BLOCKED_IP_NETWORKS
        )

        # Check all resolved IPs
        for family, socktype, proto, canonname, sockaddr in addr_info:
            ip_str = str(sockaddr[0])
            try:
                if _is_in_networks(ip_str, blocked_networks):
                    return (
                        False,
                        f"URL resolves to blocked IP address: {ip_str}",
                    )
            except ValueError:
                return False, f"Invalid IP address resolved: {ip_str}"

        return True, ""

    except Exception as e:  # noqa: BLE001
        # Its text quotes a port that isn't one, which can be a password's start.
        return False, f"URL validation error: {type(e).__name__}"


class DownloadTooLarge(OSError):
    """A server sent more than the download may be."""


class _DownloadLimits:
    """When a whole download must be done, and how much it may read. The socket
    keeps both, so they hold for headers and redirects as well. Its own timeout
    does not limit the whole: it starts again with every byte. longest_silence is
    how long one read may wait at most."""

    def __init__(
        self, seconds: float, max_bytes: int, longest_silence: float | None = None
    ) -> None:
        self._end = monotonic() + seconds
        self._longest_silence = longest_silence
        self._max_bytes = max_bytes
        self._bytes_left = max_bytes + DOWNLOAD_OVERHEAD_BYTES

    @property
    def time_is_up(self) -> bool:
        return monotonic() >= self._end

    def count(self, received: int) -> None:
        """Take off what a read got. DownloadTooLarge if it was too much."""
        self._bytes_left -= received
        if self._bytes_left < 0:
            raise DownloadTooLarge(f"The answer is larger than {self._max_bytes} bytes")

    def time_left(self) -> float:
        """Seconds left, for a socket's timeout. TimeoutError if there are none."""
        left = self._end - monotonic()
        if left <= 0:
            raise TimeoutError("The download's time is up")
        return left

    def time_for_a_read(self) -> float:
        """time_left(), or less for a server that has gone silent. Also for the
        connection and the TLS handshake before the first one."""
        left = self.time_left()
        if self._longest_silence is None:
            return left
        return min(left, self._longest_silence)


# How long to wait for one address of a name while there are others to try.
ADDRESS_SECONDS = 3.0

# Each read gets the time that is left, so it ends by itself. A shutdown() from
# another thread would not do: on Windows it does not wake a read.


class _DeadlineSocket(socket.socket):
    limits: _DownloadLimits | None = None

    @override
    def recv_into(self, buffer: Buffer, nbytes: int = 0, flags: int = 0) -> int:
        if self.limits is None:
            return super().recv_into(buffer, nbytes, flags)
        self.settimeout(self.limits.time_for_a_read())
        received = super().recv_into(buffer, nbytes, flags)
        self.limits.count(received)
        return received


class _DeadlineTLSSocket(ssl.SSLSocket):
    limits: _DownloadLimits | None = None

    @override
    def recv_into(
        self, buffer: Buffer, nbytes: int | None = None, flags: int = 0
    ) -> int:
        if self.limits is None:
            return super().recv_into(buffer, nbytes, flags)
        self.settimeout(self.limits.time_for_a_read())
        received = super().recv_into(buffer, nbytes, flags)
        self.limits.count(received)
        return received


def _create_validated_connection(
    address: tuple[str, int],
    timeout: float | None = None,
    source_address: tuple[str, int] | None = None,
    *,
    allow_private: bool = False,
    own_server: Server | None = None,
    limits: _DownloadLimits | None = None,
) -> socket.socket:
    """socket.create_connection that connects only to addresses it validated.

    Resolving once and connecting to the checked sockaddr closes the DNS
    rebinding window between validate_url_safety() and the fetch, and also
    covers redirects, which never pass through validate_url_safety().
    """
    host, port = address
    if host.lower() in BLOCKED_HOSTNAMES:
        raise OSError(f"Hostname '{host}' is blocked")
    blocked_networks = (
        ALWAYS_BLOCKED_IP_NETWORKS if allow_private else BLOCKED_IP_NETWORKS
    )
    addr_info = look_up_blocking(host, port, type=socket.SOCK_STREAM)
    is_own_server = (host.lower(), port) == own_server
    for *_, sockaddr in addr_info:
        if not is_own_server and _is_in_networks(str(sockaddr[0]), blocked_networks):
            raise OSError(f"'{host}' resolves to blocked IP address: {sockaddr[0]}")

    error: OSError | None = None
    for number, (family, socktype, proto, _, sockaddr) in enumerate(addr_info, 1):
        sock = _DeadlineSocket(family, socktype, proto)
        sock.limits = limits
        try:
            if limits is not None:
                timeout = limits.time_for_a_read()
                if number < len(addr_info):  # leave the others half of it or more
                    timeout = min(ADDRESS_SECONDS, timeout / 2)
            if timeout is not None:
                sock.settimeout(timeout)
            if source_address:
                sock.bind(source_address)
            sock.connect(sockaddr)
            if limits is not None:  # for a TLS handshake
                sock.settimeout(limits.time_for_a_read())
            return sock
        except OSError as exc:
            error = exc
            sock.close()
    raise error or OSError(f"Could not connect to '{host}'")


class _ValidatedHTTPConnection(http.client.HTTPConnection):
    def __init__(
        self,
        host: str,
        port: int | None = None,
        timeout: float | None = None,
        source_address: tuple[str, int] | None = None,
        blocksize: int = 8192,
        *,
        allow_private: bool = False,
        own_server: Server | None = None,
        limits: _DownloadLimits | None = None,
    ) -> None:
        super().__init__(host, port, timeout, source_address, blocksize)
        self._create_connection = partial(
            _create_validated_connection,
            allow_private=allow_private,
            own_server=own_server,
            limits=limits,
        )


@cache
def tls_context() -> ssl.SSLContext:
    """For every download, with the certificates that the system trusts, and with
    certifi's, as a system can have none where Python looks. They are loaded once,
    because nothing can interrupt that when a download's time is up. A certificate
    that the system gets later counts after a restart."""
    context = ssl.create_default_context()
    context.load_verify_locations(certifi.where())
    context.set_alpn_protocols(["http/1.1"])  # as http.client's own context
    context.sslsocket_class = _DeadlineTLSSocket
    return context


class _ValidatedHTTPSConnection(http.client.HTTPSConnection):
    # TLS SNI and certificate checks still use the hostname (self.host).
    def __init__(
        self,
        host: str,
        port: int | None = None,
        timeout: float | None = None,
        source_address: tuple[str, int] | None = None,
        blocksize: int = 8192,
        *,
        allow_private: bool = False,
        own_server: Server | None = None,
        limits: _DownloadLimits | None = None,
    ) -> None:
        super().__init__(
            host,
            port,
            timeout=timeout,
            source_address=source_address,
            context=tls_context(),
            blocksize=blocksize,
        )
        self._create_connection = partial(
            _create_validated_connection,
            allow_private=allow_private,
            own_server=own_server,
            limits=limits,
        )
        self._limits = limits

    @override
    def connect(self) -> None:
        super().connect()
        if isinstance(self.sock, _DeadlineTLSSocket):
            self.sock.limits = self._limits


class _ValidatedHTTPHandler(urllib.request.HTTPHandler):
    def __init__(
        self,
        allow_private: bool,
        own_server: Server | None,
        limits: _DownloadLimits | None,
    ) -> None:
        super().__init__()
        self._allow_private = allow_private
        self._own_server = own_server
        self._limits = limits

    def http_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        return self.do_open(
            partial(
                _ValidatedHTTPConnection,
                allow_private=self._allow_private,
                own_server=self._own_server,
                limits=self._limits,
            ),
            req,
        )


# Not an HTTPSHandler: since Python 3.12 that loads the certificates when it is made,
# which is for every download, over plain http too.
class _ValidatedHTTPSHandler(urllib.request.AbstractHTTPHandler):
    https_request = urllib.request.AbstractHTTPHandler.do_request_

    def __init__(
        self,
        allow_private: bool,
        own_server: Server | None,
        limits: _DownloadLimits | None,
    ) -> None:
        super().__init__()
        self._allow_private = allow_private
        self._own_server = own_server
        self._limits = limits

    def https_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        return self.do_open(
            partial(
                _ValidatedHTTPSConnection,
                allow_private=self._allow_private,
                own_server=self._own_server,
                limits=self._limits,
            ),
            req,
        )


class _ClosingRedirectHandler(urllib.request.HTTPRedirectHandler):
    """urllib's reads the body of a redirect and then closes it, so one that can't
    be read, as it is too large or takes too long, would stay open."""

    @override
    def http_error_302(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: http.client.HTTPMessage,
    ) -> http.client.HTTPResponse | None:
        try:
            return super().http_error_302(req, fp, code, msg, headers)
        except urllib.error.HTTPError:
            raise  # it holds the answer, for whoever wants to read it
        except BaseException:
            fp.close()
            raise

    http_error_301 = http_error_303 = http_error_302
    http_error_307 = http_error_308 = http_error_302


def safe_urlopen(
    request: urllib.request.Request | str,
    timeout: float,
    allow_private: bool = False,
    limits: _DownloadLimits | None = None,
    own_server: Server | None = None,
) -> http.client.HTTPResponse:
    """urlopen that re-validates every connection, including redirects.

    Call validate_url_safety() first for a readable rejection reason; this
    enforces the same policy on the address actually connected to. Proxies
    are disabled (a proxy would resolve the target itself), and only
    http/https are handled, so redirects to ftp:// or file:// fail.
    """
    opener = urllib.request.OpenerDirector()
    for handler in (
        urllib.request.ProxyHandler({}),
        urllib.request.UnknownHandler(),
        _ValidatedHTTPHandler(allow_private, own_server, limits),
        _ValidatedHTTPSHandler(allow_private, own_server, limits),
        urllib.request.HTTPDefaultErrorHandler(),
        _ClosingRedirectHandler(),
        urllib.request.HTTPErrorProcessor(),
    ):
        opener.add_handler(handler)
    return opener.open(request, timeout=timeout)


@contextmanager
def safe_urlopen_within(
    seconds: float,
    request: urllib.request.Request | str,
    allow_private: bool = False,
    max_bytes: int = MAX_IMAGE_SIZE_BYTES,
    own_server: Server | None = None,
    longest_silence: float | None = None,
) -> Generator[http.client.HTTPResponse, None, None]:
    """safe_urlopen for a response that must be read within seconds in all,
    however slowly the server sends. TimeoutError when it is not.
    DownloadTooLarge when the server sends more than max_bytes and
    DOWNLOAD_OVERHEAD_BYTES, redirects included. For a download that may take many
    minutes, longest_silence ends it sooner when the server sends nothing for so many
    seconds: a TimeoutError too.

    Two steps are not under the limit, for nothing can interrupt them: the look-up
    of the address, for which the system can wait for a DNS server for ten seconds
    and more, and loading the certificates, once, for the first download over https.
    The time they take counts, so the download ends after them when none is left."""
    # Each read waits for the time that is left, so the socket's own timeout means
    # the same, even if the clock, which is coarse on Windows, shows time left.
    limits = _DownloadLimits(seconds, max_bytes, longest_silence)
    try:
        with safe_urlopen(
            request, seconds, allow_private, limits, own_server
        ) as response:
            yield response
    except Exception as exc:
        cause = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        if limits.time_is_up or isinstance(cause, TimeoutError):
            if longest_silence is not None and not limits.time_is_up:
                raise TimeoutError(f"Nothing came for {longest_silence} s") from exc
            raise TimeoutError(f"Not done within {seconds} s") from exc
        raise


# =============================================================================
# File Type Validation Functions
# =============================================================================


def is_allowed_image_extension(path: str) -> bool:
    """
    Check if file extension is in allowlist.

    For remote URLs (http/https), allows URLs without extensions since content
    will be validated after download via Content-Type header and PIL validation.
    For local files, extension must be in the allowlist.

    Args:
        path: File path or URL to check

    Returns:
        bool: True if extension is allowed or if remote URL without extension
    """
    # Parse URL to remove query strings and fragments
    parsed = urllib.parse.urlparse(path)

    # Use parsed path component for URLs (http/https or if netloc is present)
    if parsed.scheme in ("http", "https") or parsed.netloc:
        path_to_check = parsed.path
    else:
        # Keep original path for local files
        path_to_check = path

    ext = os.path.splitext(path_to_check.lower())[1]

    # For remote URLs, allow no extension (e.g., CDN URLs like https://cdn.example.com/image/abc123)
    # Content will be validated after download via Content-Type header and PIL validation
    if parsed.scheme in ("http", "https"):
        return ext in ALLOWED_IMAGE_EXTENSIONS or not ext

    # For local files, extension must be in allowlist
    return ext in ALLOWED_IMAGE_EXTENSIONS


def validate_image_mime_type(file_path: str) -> bool:
    """
    Validate file MIME type using multiple methods.

    Args:
        file_path: Path to file to validate (must be pre-validated by validate_local_path)

    Returns:
        bool: True if MIME type is allowed
    """
    try:
        # Try to open with PIL to detect format from content
        # lgtm[py/path-injection] - file_path is validated by validate_local_path before calling this function
        with Image.open(file_path) as img:
            # PIL format detection (more reliable than imghdr)
            if img.format is None:
                return False

            # Check if PIL format is in allowed list
            if img.format.upper() not in ALLOWED_PIL_FORMATS:
                return False

        # Additional MIME check using file extension
        mime_type, _ = mimetypes.guess_type(file_path)
        return not (mime_type and mime_type not in ALLOWED_MIME_TYPES)
    except Exception:  # noqa: BLE001
        return False


class TooManyScans(BadValue):
    """A JPEG that would take very long to decode (MAX_JPEG_SCANS)."""

    def __init__(self) -> None:
        super().__init__(
            Message(
                "picture_too_slow_to_open",
                "This JPEG takes very long to open, because of how it was saved. Save it"
                " again as a PNG or JPEG.",
            )
        )


def refuse_too_many_scans(image: Image.Image) -> None:
    """Raise TooManyScans for a JPEG with more than MAX_JPEG_SCANS. To call before
    the picture is decoded: this only looks through the file."""
    if not isinstance(image, JpegImageFile) or image.fp is None:
        return
    place = image.fp.tell()
    image.fp.seek(0)
    data = image.fp.read()
    image.fp.seek(place)
    if _has_more_scans_than(MAX_JPEG_SCANS, data):
        raise TooManyScans


# The markers that end a scan or begin a part of the file. Not those within a scan, nor
# FF 00, which stands for an FF in its data.
_JPEG_MARKER = re.compile(rb"\xff([\xc0-\xcf\xd9-\xfe])")
_END_OF_JPEG = b"\xd9"
_START_OF_SCAN = b"\xda"


def _has_more_scans_than(most: int, jpeg: bytes) -> bool:
    """Goes from part to part as a decoder does: the notes of a camera can hold a JPEG
    of their own, whose scans don't count."""
    scans = 0
    marker = _JPEG_MARKER.search(jpeg)
    while marker is not None and marker[1] != _END_OF_JPEG:
        if marker[1] == _START_OF_SCAN:
            scans += 1
            if scans > most:
                return True
        length = int.from_bytes(jpeg[marker.end() : marker.end() + 2], "big")
        marker = _JPEG_MARKER.search(jpeg, marker.end() + length)
    return False


def validate_pil_image(image: Image.Image) -> bool:
    """
    Validate PIL image format, dimensions, the scans of a JPEG (MAX_JPEG_SCANS) and,
    for animations, frame count (MAX_IMAGE_FRAMES) and total pixels across frames
    (MAX_ANIMATION_PIXELS).

    Args:
        image: PIL Image object

    Returns:
        bool: True if image format and size are allowed
    """
    # Check format
    if image.format not in ALLOWED_PIL_FORMATS:
        _LOGGER.warning("Rejected unsupported image format: %s", image.format)
        return False

    # Check pixel dimensions (prevent decompression bombs)
    if image.width * image.height > MAX_IMAGE_PIXELS:
        _LOGGER.warning(
            "Image too large: %sx%s pixels (max %s)",
            image.width,
            image.height,
            MAX_IMAGE_PIXELS,
        )
        return False

    try:
        refuse_too_many_scans(image)
    except TooManyScans:
        _LOGGER.warning("Too many scans in a JPEG (max %s)", MAX_JPEG_SCANS)
        return False

    # Counting frames only walks frame headers; n_frames restores the position.
    try:
        n_frames = getattr(image, "n_frames", 1)
    except Exception:  # noqa: BLE001
        _LOGGER.warning("Could not count image frames")
        return False
    if n_frames > MAX_IMAGE_FRAMES:
        _LOGGER.warning("Too many frames: %s (max %s)", n_frames, MAX_IMAGE_FRAMES)
        return False
    if n_frames * image.width * image.height > MAX_ANIMATION_PIXELS:
        _LOGGER.warning(
            "Animation too large: %s frames of %sx%s (max %s total pixels)",
            n_frames,
            image.width,
            image.height,
            MAX_ANIMATION_PIXELS,
        )
        return False

    return True


def build_browser_request(url: str) -> urllib.request.Request:
    """
    Build a URL request with browser-like headers to avoid hotlink blocking.

    Args:
        url: URL to create request for

    Returns:
        urllib.request.Request with User-Agent and Referer headers
    """
    parsed = urllib.parse.urlsplit(url)
    origin = (
        f"{parsed.scheme}://{parsed.netloc}/" if parsed.scheme and parsed.netloc else ""
    )
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/141.0.0.0 Safari/537.36"
        ),
        "Referer": origin,  # helps with sites that block direct hotlinks (e.g., JSTOR)
    }
    return urllib.request.Request(url, headers=headers)
