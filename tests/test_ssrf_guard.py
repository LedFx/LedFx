"""SSRF guard: embedded IPv4 in IPv6, DNS rebinding and redirects."""

import ipaddress
import socket
import ssl
import threading
import time
import urllib.error
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from functools import partial
from http.client import IncompleteRead
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from ledfx.errors import Invalid, NotReady
from ledfx.utilities import security_utils
from ledfx.utilities.security_utils import (
    DownloadTooLarge,
    is_blocked_ip,
    safe_urlopen,
    safe_urlopen_within,
    validate_url_safety,
)
from ledfx.utils import image_from_url
from tests.test_utilities.sentences import refused_with
from tests.test_utilities.slow_server import HEADERS, slow_server

BYPASS_VECTORS = [
    "::ffff:127.0.0.1",  # IPv4-mapped loopback
    "::ffff:169.254.169.254",  # IPv4-mapped cloud metadata
    "::127.0.0.1",  # IPv4-compatible
    "64:ff9b::a9fe:a9fe",  # NAT64 -> 169.254.169.254
    "64:ff9b::7f00:1",  # NAT64 -> 127.0.0.1
    "64:ff9b::a00:1",  # NAT64 -> 10.0.0.1
    "64:ff9b:1::a9fe:a9fe",  # NAT64 local-use
    "2002:7f00:1::",  # 6to4 -> 127.0.0.1
    "2002:a9fe:a9fe::",  # 6to4 -> 169.254.169.254
    "2001:0000:4136:e378:8000:63bf:7eff:fffe",  # Teredo -> 127.0.0.1 client
    "100.64.0.1",  # CGNAT
]


@pytest.mark.parametrize("address", BYPASS_VECTORS)
def test_transition_addresses_are_blocked(address: str) -> None:
    assert is_blocked_ip(address)
    host = f"[{address}]" if ":" in address else address
    safe, _ = validate_url_safety(f"http://{host}/image.png")
    assert not safe


@pytest.mark.parametrize(
    "address", ["::ffff:169.254.169.254", "64:ff9b::7f00:1", "2002:7f00:1::"]
)
def test_allow_private_still_blocks_embedded_loopback_and_metadata(
    address: str,
) -> None:
    safe, _ = validate_url_safety(f"http://[{address}]/", allow_private=True)
    assert not safe


def test_public_destinations_remain_allowed() -> None:
    assert not is_blocked_ip("64:ff9b::808:808")  # NAT64 to a public IPv4
    assert not is_blocked_ip("2606:4700:4700::1111")
    assert not is_blocked_ip("8.8.8.8")
    safe, _ = validate_url_safety("http://100.64.0.5/a.png", allow_private=True)
    assert safe


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path.startswith("/redirect?to="):
            self.send_response(302)
            self.send_header("Location", self.path.split("?to=", 1)[1])
            self.end_headers()
            return
        self.send_response(200)
        self.end_headers()
        is_internal = isinstance(self.server, _IPv6Server)
        self.wfile.write(b"internal" if is_internal else b"ok")

    def log_message(self, format: str, *args: object) -> None:
        pass


class _IPv6Server(ThreadingHTTPServer):
    address_family = socket.AF_INET6


# Threading: a client that connects and stays silent, such as another test
# process that used this port before, can't keep the server from stopping.
def _serve(server: ThreadingHTTPServer) -> Iterator[int]:
    thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


@pytest.fixture
def public_port() -> Iterator[int]:
    yield from _serve(ThreadingHTTPServer(("127.0.0.1", 0), _Handler))


@pytest.fixture
def internal_port() -> Iterator[int]:
    try:
        server = _IPv6Server(("::1", 0), _Handler)
    except OSError:
        pytest.skip("IPv6 loopback unavailable")
    yield from _serve(server)


@pytest.fixture(autouse=True)
def treat_ipv6_loopback_as_internal(request: pytest.FixtureRequest) -> Iterator[None]:
    # The 127.0.0.1 server stands in for a public host; [::1] is "internal".
    if "public_port" not in request.fixturenames:
        yield
        return
    blocked = [ipaddress.ip_network("::1/128")]
    with (
        patch.object(security_utils, "BLOCKED_IP_NETWORKS", blocked),
        patch.object(security_utils, "ALWAYS_BLOCKED_IP_NETWORKS", blocked),
    ):
        yield


def test_safe_urlopen_fetches_allowed_host(public_port: int) -> None:
    with safe_urlopen(f"http://127.0.0.1:{public_port}/a.png", timeout=5) as resp:
        assert resp.read() == b"ok"


def test_safe_urlopen_within_returns_an_answer_in_time(public_port: int) -> None:
    url = f"http://127.0.0.1:{public_port}/a.png"
    with safe_urlopen_within(5, url) as resp:
        assert resp.read() == b"ok"


@pytest.mark.parametrize(
    ("scheme", "first", "drip"),
    [
        pytest.param("http", HEADERS + b"x", b"x", id="body byte by byte"),
        pytest.param("http", HEADERS + b"x", b"", id="body stalls"),
        pytest.param("http", b"HTTP/1.1 200 OK\r\nX: ", b"x", id="headers"),
        pytest.param("http", b"", b"", id="no answer"),
        # The start of a 16 KB TLS handshake record.
        pytest.param("https", b"\x16\x03\x03\x40\x00", b"\x02", id="handshake"),
    ],
)
@pytest.mark.usefixtures("public_port")
def test_safe_urlopen_within_limits_the_whole_download(
    scheme: str, first: bytes, drip: bytes
) -> None:
    security_utils.tls_context()  # loaded once, and not by this download
    started = time.monotonic()
    with (
        slow_server(first, drip) as port,
        pytest.raises(TimeoutError, match=r"0\.3"),
        safe_urlopen_within(0.3, f"{scheme}://127.0.0.1:{port}/a.png") as resp,
    ):
        resp.read()
    assert time.monotonic() - started < 3


def test_the_trusted_certificates_are_loaded_once(
    server_tls: ssl.SSLContext, public_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing can interrupt that when a download's time is up."""
    loads: list[ssl.SSLContext] = []
    load = ssl.SSLContext.load_default_certs

    def load_default_certs(context: ssl.SSLContext, *purpose: ssl.Purpose) -> None:
        loads.append(context)
        load(context, *purpose)

    monkeypatch.setattr(ssl.SSLContext, "load_default_certs", load_default_certs)
    fetch = partial(safe_urlopen, timeout=5)
    for get in (fetch, partial(safe_urlopen_within, 5)):
        with get(f"http://127.0.0.1:{public_port}/a.png") as response:
            assert response.read() == b"ok"
    assert loads == []  # http needs none
    for _ in range(2):
        with (
            slow_server(HEADERS + b"x", b"x", server_tls) as port,
            safe_urlopen_within(5, f"https://127.0.0.1:{port}/a.png") as response,
        ):
            assert response.read(1) == b"x"
    assert len(loads) == 1


@pytest.mark.parametrize("first", [b"", HEADERS + b"x"], ids=["no answer", "body"])
@pytest.mark.usefixtures("public_port")
def test_safe_urlopen_within_says_the_limit_when_the_socket_notices_first(
    first: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The clock is coarse on Windows: it can show a moment left."""
    monkeypatch.setattr(security_utils._DownloadLimits, "time_is_up", False)
    with (
        slow_server(first, b"") as port,
        pytest.raises(TimeoutError, match=r"0\.3"),
        safe_urlopen_within(0.3, f"http://127.0.0.1:{port}/a.png") as resp,
    ):
        resp.read()


@pytest.mark.parametrize(
    ("scheme", "first"),
    [
        pytest.param("http", HEADERS + b"x", id="body"),
        pytest.param("https", b"", id="handshake"),
    ],
)
@pytest.mark.usefixtures("public_port")
def test_safe_urlopen_within_gives_up_a_server_that_has_gone_silent(
    scheme: str, first: bytes
) -> None:
    """Long before the time of a large download is up."""
    with (
        slow_server(first, b"") as port,
        pytest.raises(TimeoutError, match=r"0\.3"),
        safe_urlopen_within(
            5, f"{scheme}://127.0.0.1:{port}/a.png", longest_silence=0.3
        ) as resp,
    ):
        resp.read()


# Newer versions of Python refuse this answer themselves.
NEGATIVE_CHUNK = (
    b"HTTP/1.1 200 OK\r\nContent-Type: image/png\r\n"
    b"Transfer-Encoding: chunked\r\n\r\n-1\r\n"
)
ENDLESS_REDIRECT = b"HTTP/1.1 302 Found\r\nLocation: /b.png\r\n\r\n"
FLOOD = bytes(4 * 1024 * 1024)  # every 50 ms


@pytest.mark.parametrize("over_tls", [False, True], ids=["http", "https"])
@pytest.mark.parametrize(
    "first",
    [
        pytest.param(HEADERS, id="endless body"),
        pytest.param(NEGATIVE_CHUNK, id="negative chunk"),
        pytest.param(ENDLESS_REDIRECT, id="endless redirect"),
    ],
)
@pytest.mark.usefixtures("public_port")
def test_safe_urlopen_within_limits_what_is_read(
    server_tls: ssl.SSLContext, first: bytes, over_tls: bool
) -> None:
    scheme = "https" if over_tls else "http"
    with (
        slow_server(first, FLOOD, server_tls if over_tls else None) as port,
        pytest.raises((DownloadTooLarge, IncompleteRead)) as raised,
        safe_urlopen_within(
            5, f"{scheme}://127.0.0.1:{port}/a.png", max_bytes=1000
        ) as resp,
    ):
        resp.read()
    if isinstance(raised.value, IncompleteRead):
        assert first is NEGATIVE_CHUNK
        assert raised.value.partial == b""


def _answer(start: bytes, size: int) -> bytes:
    return start + b"Content-Length: %d\r\n\r\n" % size + bytes(size)


@pytest.mark.usefixtures("public_port")
def test_safe_urlopen_within_reads_an_answer_as_large_as_allowed() -> None:
    with (
        slow_server(_answer(b"HTTP/1.1 200 OK\r\n", 1000)) as port,
        safe_urlopen_within(
            5, f"http://127.0.0.1:{port}/a.png", max_bytes=1000
        ) as resp,
    ):
        assert resp.read() == bytes(1000)


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(_answer(b"HTTP/1.1 200 OK\r\n", 2_000_000), id="one answer"),
        # Each is within the limit, two are not.
        pytest.param(
            _answer(b"HTTP/1.1 302 Found\r\nLocation: /a.png\r\n", 600_000),
            id="redirects",
        ),
    ],
)
@pytest.mark.usefixtures("public_port")
def test_safe_urlopen_within_adds_up_what_is_read(answer: bytes) -> None:
    with (
        slow_server(answer) as port,
        pytest.raises(DownloadTooLarge),
        safe_urlopen_within(
            5, f"http://127.0.0.1:{port}/a.png", max_bytes=1000
        ) as resp,
    ):
        resp.read()


@pytest.mark.parametrize(
    ("code", "drip", "seconds", "error"),
    [
        pytest.param(302, FLOOD, 5, DownloadTooLarge, id="too large"),
        pytest.param(308, b"", 0.3, TimeoutError, id="stalls"),
    ],
)
@pytest.mark.usefixtures("public_port")
def test_a_redirect_that_cannot_be_read_is_closed(
    monkeypatch: pytest.MonkeyPatch,
    code: int,
    drip: bytes,
    seconds: float,
    error: type[Exception],
) -> None:
    sockets: list[socket.socket] = []
    connect = socket.socket.connect

    def connect_and_note(sock: socket.socket, address: tuple[str, int]) -> None:
        sockets.append(sock)
        connect(sock, address)

    monkeypatch.setattr(security_utils._DeadlineSocket, "connect", connect_and_note)
    redirect = b"HTTP/1.1 %d Moved\r\nLocation: /b.png\r\n\r\n" % code
    with (
        slow_server(redirect, drip) as port,
        pytest.raises(error),
        safe_urlopen_within(seconds, f"http://127.0.0.1:{port}/a.png", max_bytes=1000),
    ):
        pass
    assert [sock.fileno() for sock in sockets] == [-1]


@pytest.mark.usefixtures("public_port")
def test_safe_urlopen_within_tries_the_next_address_in_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A name can have an address that no longer answers, often an IPv6 one."""
    silent = ("127.0.0.1", 1)
    connect = socket.socket.connect

    def connect_or_wait(sock: socket.socket, address: tuple[str, int]) -> None:
        if address != silent:
            return connect(sock, address)
        time.sleep(sock.gettimeout() or 0)
        raise TimeoutError("timed out")

    monkeypatch.setattr(security_utils._DeadlineSocket, "connect", connect_or_wait)
    with slow_server(_answer(b"HTTP/1.1 200 OK\r\n", 2)) as port:
        addresses = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", address)
            for address in (silent, ("127.0.0.1", port))
        ]
        with (
            patch.object(security_utils.socket, "getaddrinfo", return_value=addresses),
            safe_urlopen_within(1, f"http://panel.test:{port}/a.png") as resp,
        ):
            assert resp.read() == bytes(2)


@pytest.mark.parametrize(
    "first",
    [
        pytest.param(HEADERS, id="endless body"),
        pytest.param(ENDLESS_REDIRECT, id="endless redirect"),
    ],
)
@pytest.mark.usefixtures("public_port")
def test_a_picture_without_end_is_too_large(first: bytes) -> None:
    with (
        slow_server(first, FLOOD) as port,
        refused_with(Invalid, "picture_download_too_large"),
    ):
        image_from_url(f"http://127.0.0.1:{port}/a.png", timeout=5)


@pytest.mark.usefixtures("public_port")
def test_a_picture_that_comes_byte_by_byte_is_given_up() -> None:
    started = time.monotonic()
    with slow_server(HEADERS + b"x", b"x") as port, pytest.raises(NotReady):
        image_from_url(f"http://127.0.0.1:{port}/a.png", timeout=0.3)
    assert time.monotonic() - started < 3


@pytest.fixture
def server_tls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[ssl.SSLContext]:
    """For a server on 127.0.0.1 whose certificate the client trusts."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "slow server")])
    address = x509.IPAddress(ipaddress.ip_address("127.0.0.1"))
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(hours=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([address]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
        .public_bytes(serialization.Encoding.PEM)
    )
    trusted = tmp_path / "trusted.pem"
    trusted.write_bytes(certificate)
    monkeypatch.setenv("SSL_CERT_FILE", str(trusted))
    both = tmp_path / "server.pem"
    both.write_bytes(
        certificate
        + key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(both)
    security_utils.tls_context.cache_clear()  # it trusts other certificates
    yield context
    security_utils.tls_context.cache_clear()


@pytest.mark.parametrize(
    "drip", [pytest.param(b"x", id="byte by byte"), pytest.param(b"", id="stalls")]
)
@pytest.mark.usefixtures("public_port")
def test_safe_urlopen_within_limits_a_body_over_tls(
    server_tls: ssl.SSLContext, drip: bytes
) -> None:
    started = time.monotonic()
    with (
        slow_server(HEADERS + b"x", drip, server_tls) as port,
        pytest.raises(TimeoutError, match="1"),
        safe_urlopen_within(1, f"https://127.0.0.1:{port}/a.png") as resp,
    ):
        assert resp.read(1) == b"x"  # the certificate was accepted
        resp.read()
    assert time.monotonic() - started < 4


def test_a_system_without_certificates_has_those_of_certifi(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """As a Mac can be, where Python looks for them."""
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "none"))
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path))
    security_utils.tls_context.cache_clear()
    try:
        assert security_utils.tls_context().cert_store_stats()["x509_ca"] > 100
    finally:
        security_utils.tls_context.cache_clear()


@pytest.mark.parametrize("trusted", [True, False])
@pytest.mark.usefixtures("public_port")
def test_a_server_must_show_a_certificate_for_its_name(
    server_tls: ssl.SSLContext, monkeypatch: pytest.MonkeyPatch, trusted: bool
) -> None:
    """The one for 127.0.0.1 is no good for another host, or when nobody trusts it."""
    look_up = socket.getaddrinfo

    def getaddrinfo(_host: str, *options: int) -> object:
        return look_up("127.0.0.1", *options)

    monkeypatch.setattr(security_utils.socket, "getaddrinfo", getaddrinfo)
    if not trusted:
        monkeypatch.delenv("SSL_CERT_FILE")
    host = "other.test" if trusted else "127.0.0.1"
    with (
        slow_server(HEADERS + b"x", b"x", server_tls) as port,
        pytest.raises(urllib.error.URLError, match="CERTIFICATE_VERIFY_FAILED"),
        safe_urlopen_within(5, f"https://{host}:{port}/a.png"),
    ):
        pass


def test_safe_urlopen_within_keeps_other_errors(
    public_port: int, internal_port: int
) -> None:
    target = f"http://[::1]:{internal_port}/a.png"
    url = f"http://127.0.0.1:{public_port}/redirect?to={target}"
    with (
        pytest.raises(urllib.error.URLError, match="::1"),
        safe_urlopen_within(5, url),
    ):
        pass


def test_redirect_to_internal_host_is_blocked(
    public_port: int, internal_port: int
) -> None:
    target = f"http://[::1]:{internal_port}/a.png"
    url = f"http://127.0.0.1:{public_port}/redirect?to={target}"
    with pytest.raises(urllib.error.URLError, match="::1"):
        safe_urlopen(url, timeout=5)


@pytest.fixture
def own_port() -> Iterator[int]:
    """Of a server on LedFx's computer, whose address nothing makes public."""
    yield from _serve(ThreadingHTTPServer(("127.0.0.1", 0), _Handler))


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
def test_a_server_that_the_user_entered_may_be_anywhere(
    own_port: int, host: str
) -> None:
    url, server = f"http://{host}:{own_port}/a.png", (host, own_port)
    assert validate_url_safety(url, own_server=server) == (True, "")
    with safe_urlopen(url, timeout=5, own_server=server) as response:
        assert response.read() == b"ok"
    with safe_urlopen_within(5, url, own_server=server) as response:
        assert response.read() == b"ok"


@pytest.mark.parametrize(
    "own_server", [None, ("127.0.0.1", 1), ("localhost", None)], ids=str
)
def test_nothing_else_there_is_reached(
    own_port: int, own_server: tuple[str, int | None] | None
) -> None:
    """Not another port of it, and not another name for it."""
    url = f"http://127.0.0.1:{own_port}/a.png"
    server = None if own_server is None else (own_server[0], own_server[1] or own_port)
    assert not validate_url_safety(url, own_server=server)[0]
    with pytest.raises(urllib.error.URLError, match=r"127\.0\.0\.1"):
        safe_urlopen(url, timeout=5, own_server=server)


def test_a_server_that_the_user_entered_leads_nowhere_else(own_port: int) -> None:
    url = f"http://127.0.0.1:{own_port}/redirect?to=http://127.0.0.1:1/a.png"
    with pytest.raises(urllib.error.URLError, match=r"127\.0\.0\.1"):
        safe_urlopen(url, timeout=5, own_server=("127.0.0.1", own_port))


def test_redirect_to_non_http_scheme_is_refused(public_port: int) -> None:
    url = f"http://127.0.0.1:{public_port}/redirect?to=ftp://127.0.0.1/a.png"
    with pytest.raises(urllib.error.URLError, match="unknown url type"):
        safe_urlopen(url, timeout=5)


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_a_connection_checks_the_address_it_goes_to(scheme: str) -> None:
    inside = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", 443))]
    with (
        patch.object(security_utils.socket, "getaddrinfo", return_value=inside),
        patch.object(security_utils.socket, "socket"),  # never a real connection
        patch.object(security_utils, "_DeadlineSocket") as sock,
        pytest.raises(urllib.error.URLError, match=r"10\.0\.0\.1"),
    ):
        safe_urlopen(f"{scheme}://inside.test/a.png", timeout=2)
    sock.assert_not_called()


def test_dns_rebinding_cannot_swap_the_validated_address() -> None:
    public = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))]
    internal = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 80))]
    with patch.object(
        security_utils.socket, "getaddrinfo", side_effect=[public, internal]
    ):
        assert validate_url_safety("http://rebind.test/a.png")[0]
        # The fetch resolves again and must refuse, not connect to 127.0.0.1.
        with (
            patch.object(security_utils, "_DeadlineSocket") as sock,
            pytest.raises(urllib.error.URLError, match=r"127\.0\.0\.1"),
        ):
            safe_urlopen("http://rebind.test/a.png", timeout=5)
        sock.assert_not_called()
