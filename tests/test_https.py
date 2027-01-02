"""LedFx over HTTPS, with real TLS on this computer: what it serves there, and what
it says about a certificate that it can't use."""

import asyncio
import logging
import os
import signal
import ssl
import sys
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import aiohttp
import pytest
import requests
from aiohttp import web
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from ledfx.configuration.models import LedFxConfig
from ledfx.configuration.paths import get_ssl_certs
from ledfx.http_manager import HttpServer
from ledfx.https import ServedCertificate
from tests.api_v2.live_client import greeted
from tests.test_utilities import mqtt_certificates as certificates
from tests.test_utilities.logged import logged
from tests.test_utilities.ports import port_of_its_own
from tests.test_utilities.running_ledfx import (
    LISTENS_ON,
    Certificate,
    RunningLedFx,
    start_ledfx,
)
from tests.test_utilities.waiting import until

HOST = "127.0.0.1"
P_256 = ec.SECP256R1()
PEM = serialization.Encoding.PEM
GOOD = Certificate(certificates.FOR_LOCALHOST, certificates.SERVER_KEY)
OF_ANOTHER_KEY = Certificate(certificates.FOR_LOCALHOST, certificates.SELF_SIGNED_KEY)
NOT_PEM = Certificate("not a certificate", "not a key")

starts_ledfx = pytest.mark.skipif(
    sys.platform == "win32", reason="the tests that start LedFx run on POSIX only"
)


def trusting() -> ssl.SSLContext:
    """As a browser that trusts the authority of these certificates."""
    return ssl.create_default_context(cadata=certificates.AUTHORITY)


def ec_key(curve: ec.EllipticCurve = P_256) -> ec.EllipticCurvePrivateKey:
    return ec.generate_private_key(curve)


def self_signed(
    key: ec.EllipticCurvePrivateKey | rsa.RSAPrivateKey,
    start: timedelta = timedelta(),
    password: bytes | None = None,
) -> Certificate:
    """A certificate for a day, from start on, counted from now."""
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, HOST)])
    begins = datetime.now(UTC) + start
    chain = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(begins)
        .not_valid_after(begins + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    encryption = (
        serialization.NoEncryption()
        if password is None
        else serialization.BestAvailableEncryption(password)
    )
    return Certificate(
        chain.public_bytes(PEM).decode(),
        key.private_bytes(PEM, serialization.PrivateFormat.PKCS8, encryption).decode(),
    )


@pytest.fixture(scope="module")
def ledfx(tmp_path_factory: pytest.TempPathFactory) -> Iterator[RunningLedFx]:
    running = start_ledfx(tmp_path_factory.mktemp("https"), certificate=GOOD)
    yield running
    running.kill()


@pytest.fixture(scope="module")
def authority(tmp_path_factory: pytest.TempPathFactory) -> str:
    return str(certificates.authority_file(tmp_path_factory.mktemp("authority")))


@pytest.fixture(scope="module")
def light(ledfx: RunningLedFx, authority: str) -> str:
    """The id of a light that shows an effect, made over HTTPS."""
    url = f"https://{HOST}:{ledfx.port_s}"
    device = {"type": "dummy", "config": {"name": "Shelf", "pixel_count": 20}}
    made = requests.post(
        f"{url}/api/devices", json=device, verify=authority, timeout=10
    )
    assert made.ok, made.text
    (virtual,) = requests.get(
        f"{url}/api/v2/virtuals", verify=authority, timeout=10
    ).json()
    light: str = virtual["id"]
    effect = requests.put(
        f"{url}/api/v2/virtuals/{light}/effect",
        json={"type": "rainbow"},
        verify=authority,
        timeout=10,
    )
    assert effect.ok, effect.text
    return light


@asynccontextmanager
async def websocket(
    ledfx: RunningLedFx, path: str, origin: str | None = None
) -> AsyncIterator[aiohttp.ClientWebSocketResponse]:
    async with (
        aiohttp.ClientSession() as session,
        session.ws_connect(
            f"wss://{HOST}:{ledfx.port_s}{path}", ssl=trusting(), origin=origin
        ) as socket,
    ):
        yield socket


async def first_binary(socket: aiohttp.ClientWebSocketResponse) -> bytes:
    async with asyncio.timeout(10):
        while True:
            message = await socket.receive()
            if message.type is aiohttp.WSMsgType.BINARY:
                data: bytes = message.data
                return data
            assert message.type is aiohttp.WSMsgType.TEXT, message


@starts_ledfx
@pytest.mark.timeout(120)
@pytest.mark.parametrize("path", ["/", "/api/info", "/api/v2/system"])
def test_https_answers_as_http_does(
    ledfx: RunningLedFx, authority: str, path: str
) -> None:
    plain = requests.get(f"http://{HOST}:{ledfx.port}{path}", timeout=10)
    secure = requests.get(
        f"https://{HOST}:{ledfx.port_s}{path}", verify=authority, timeout=10
    )

    assert plain.status_code != 404
    assert (secure.status_code, secure.text) == (plain.status_code, plain.text)


@starts_ledfx
@pytest.mark.timeout(120)
def test_the_address_ledfx_tells_works_without_the_certificates_name(
    ledfx: RunningLedFx,
) -> None:
    # LedFx doesn't know which name its certificate is for.
    info = requests.get(f"http://{HOST}:{ledfx.port}/api/info", timeout=10).json()

    assert info["url"] == f"http://localhost:{ledfx.port}"


@starts_ledfx
@pytest.mark.timeout(120)
async def test_v1_sends_a_live_preview_over_wss(
    ledfx: RunningLedFx, light: str
) -> None:
    page = f"https://{HOST}:{ledfx.port_s}"
    async with websocket(ledfx, "/api/websocket", origin=page) as socket:
        await socket.send_json(
            {
                "id": 7,
                "type": "subscribe_event",
                "event_type": "visualisation_update",
                "event_filter": {"vis_id": light},
                "binary": True,
            }
        )
        frame = await first_binary(socket)

    header = 12
    assert len(frame) == header + 20 * 3


@starts_ledfx
@pytest.mark.timeout(120)
async def test_v2_sends_a_live_preview_over_wss(
    ledfx: RunningLedFx, light: str
) -> None:
    page = f"https://{HOST}:{ledfx.port_s}"
    async with websocket(ledfx, "/api/v2/websocket", origin=page) as socket:
        client = await greeted(socket)
        answer = await client.ask("subscribe_virtual_preview", 7, virtual_id=light)
        assert answer["type"] == "ok"
        frame = await first_binary(socket)

    header = 12
    assert len(frame) == header + 20 * 3


@starts_ledfx
@pytest.mark.timeout(120)
@pytest.mark.parametrize("path", ["/api/websocket", "/api/v2/websocket"])
async def test_a_page_of_another_site_gets_no_wss(
    ledfx: RunningLedFx, path: str
) -> None:
    with pytest.raises(aiohttp.WSServerHandshakeError) as refused:
        async with websocket(ledfx, path, origin="https://elsewhere.example"):
            pass

    assert refused.value.status == 403


@starts_ledfx
@pytest.mark.timeout(120)
async def test_https_is_there_after_a_restart_and_does_not_hold_up_a_stop(
    tmp_path: Path, authority: str
) -> None:
    ledfx = await asyncio.to_thread(start_ledfx, tmp_path, certificate=GOOD)
    try:
        async with websocket(ledfx, "/api/v2/websocket") as socket:
            await greeted(socket)
            restart = f"https://{HOST}:{ledfx.port_s}/api/v2/system/restart"
            answer = await asyncio.to_thread(
                requests.post, restart, verify=authority, timeout=10
            )
            assert answer.status_code == 202
            closed = await socket.receive(timeout=20)
            assert (closed.type, closed.data) == (aiohttp.WSMsgType.CLOSE, 1012)

        started = f"{LISTENS_ON}https://0.0.0.0:{ledfx.port_s}"
        deadline = time.monotonic() + 60
        while ledfx.log().count(started) < 2:
            assert time.monotonic() < deadline, ledfx.log()
            await asyncio.sleep(0.2)
        async with websocket(ledfx, "/api/v2/websocket") as socket:
            await greeted(socket)
            ledfx.process.send_signal(signal.SIGTERM)
            assert await asyncio.to_thread(ledfx.process.wait, 15) == 0, ledfx.log()
    finally:
        ledfx.kill()


def core() -> MagicMock:
    return MagicMock(
        icon=None,
        stopping=False,
        config=LedFxConfig(),
        loop=asyncio.get_running_loop(),
    )


@asynccontextmanager
async def serving(
    config_folder: Path, port_s: int
) -> AsyncIterator[tuple[HttpServer, MagicMock]]:
    """The web server of a LedFx with this folder of settings, and that LedFx."""
    ledfx = core()
    server = HttpServer(ledfx, HOST, port_of_its_own(), port_s)
    server.build_api_v2()
    await server.start(get_ssl_certs(str(config_folder)))
    try:
        yield server, ledfx
    finally:
        await server.stop()


async def answers(url: str) -> bool:
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        async with (
            aiohttp.ClientSession() as session,
            session.get(f"{url}/api/v2/openapi.json", ssl=context) as answer,
        ):
            return answer.ok
    except aiohttp.ClientConnectionError:
        return False


def without_key(chain: Path, key: Path) -> None:
    key.unlink()


def link_that_leads_nowhere(chain: Path, key: Path) -> None:
    chain.unlink()
    chain.symlink_to(chain.parent / "archive" / "fullchain1.pem")


def not_readable(chain: Path, key: Path) -> None:
    key.chmod(0)
    try:
        key.read_bytes()
    except PermissionError:
        return
    pytest.skip("this user may read every file")


def link_into_a_closed_folder(chain: Path, key: Path) -> None:
    """As Let's Encrypt's folder "live" is."""
    closed = key.parent.parent / "live"
    closed.mkdir()
    key.rename(closed / key.name)
    key.symlink_to(closed / key.name)
    closed.chmod(0)
    if os.access(closed, os.X_OK):
        pytest.skip("this user may enter every folder")


def a_folder_instead(chain: Path, key: Path) -> None:
    key.unlink()
    key.mkdir()


def a_pipe_instead(chain: Path, key: Path) -> None:
    key.unlink()
    os.mkfifo(key)


def as_it_is(chain: Path, key: Path) -> None:
    pass


OF_ANOTHER_KIND = Certificate(certificates.FOR_LOCALHOST, self_signed(ec_key()).key)

posix_files = pytest.mark.skipif(
    sys.platform == "win32", reason="Windows has other permissions and links"
)


@pytest.mark.parametrize(
    ("certificate", "change", "named"),
    [
        pytest.param(OF_ANOTHER_KEY, as_it_is, "privkey.pem", id="another key"),
        pytest.param(OF_ANOTHER_KIND, as_it_is, "privkey.pem", id="RSA and EC"),
        pytest.param(NOT_PEM, as_it_is, "fullchain.pem", id="not PEM"),
        pytest.param(
            self_signed(rsa.generate_private_key(65537, 1024)),
            as_it_is,
            "EE_KEY_TOO_SMALL",
            id="weak key",
        ),
        pytest.param(
            self_signed(ec_key(), password=b"secret"),
            as_it_is,
            "privkey.pem",
            id="password",
        ),
        pytest.param(GOOD, without_key, "privkey.pem", id="no key"),
        pytest.param(
            GOOD,
            link_that_leads_nowhere,
            "fullchain.pem",
            id="broken link",
            marks=posix_files,
        ),
        pytest.param(
            GOOD,
            not_readable,
            "Permission denied",
            id="not readable",
            marks=posix_files,
        ),
        pytest.param(
            GOOD,
            link_into_a_closed_folder,
            "Permission denied",
            id="link into a closed folder",
            marks=posix_files,
        ),
        pytest.param(GOOD, a_folder_instead, "privkey.pem", id="a folder for a file"),
        pytest.param(
            GOOD,
            a_pipe_instead,
            "privkey.pem",
            id="a pipe for a file",
            marks=posix_files,
        ),
    ],
)
async def test_ledfx_starts_on_http_and_names_the_file_it_cannot_use(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    certificate: Certificate,
    change: Callable[[Path, Path], None],
    named: str,
) -> None:
    change(*certificate.store(tmp_path))
    port_s = port_of_its_own()

    async with serving(tmp_path, port_s) as (server, ledfx):
        assert await answers(f"http://{HOST}:{server.port}")
        assert not await answers(f"https://{HOST}:{port_s}")

    ledfx.stop.assert_not_called()
    (said,) = [record for record in caplog.records if record.levelname == "ERROR"]
    assert named in said.getMessage()


@pytest.mark.parametrize("port_s", [-5, 99_999])
async def test_an_https_port_that_does_not_exist_is_named_and_http_goes_on(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, port_s: int
) -> None:
    GOOD.store(tmp_path)

    async with serving(tmp_path, port_s) as (server, ledfx):
        assert await answers(f"http://{HOST}:{server.port}")

    ledfx.stop.assert_not_called()
    (error,) = logged(caplog, "ledfx.http_manager", logging.ERROR)
    assert str(port_s) in error.getMessage()


@posix_files
async def test_a_folder_that_ledfx_may_enter_but_not_list_is_enough(
    tmp_path: Path,
) -> None:
    chain, _key = GOOD.store(tmp_path)
    port_s = port_of_its_own()
    chain.parent.chmod(0o100)
    try:
        async with serving(tmp_path, port_s):
            assert await answers(f"https://{HOST}:{port_s}")
    finally:
        chain.parent.chmod(0o700)


async def test_a_stop_during_the_start_ends_it_before_https(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    GOOD.store(tmp_path)
    port_s = port_of_its_own()
    server = HttpServer(core(), HOST, port_of_its_own(), port_s)
    server.build_api_v2()
    start_listener = server.start_tcpsite

    async def stopped_meanwhile(
        runner: web.AppRunner, ssl_context: ssl.SSLContext | None = None
    ) -> None:
        await start_listener(runner, ssl_context)
        await server.stop()

    monkeypatch.setattr(server, "start_tcpsite", stopped_meanwhile)

    await server.start(get_ssl_certs(str(tmp_path)))

    assert not await answers(f"http://{HOST}:{server.port}")
    assert not await answers(f"https://{HOST}:{port_s}")


async def test_a_taken_https_port_is_named_and_http_goes_on(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    GOOD.store(tmp_path)
    other_program = await asyncio.start_server(lambda _reader, _writer: None, HOST, 0)
    async with other_program:
        port_s: int = other_program.sockets[0].getsockname()[1]
        async with serving(tmp_path, port_s) as (server, ledfx):
            assert await answers(f"http://{HOST}:{server.port}")

    ledfx.stop.assert_not_called()
    (error,) = logged(caplog, "ledfx.http_manager", logging.ERROR)
    assert str(port_s) in error.getMessage()


@pytest.mark.parametrize(
    "start",
    [
        pytest.param(timedelta(days=-2), id="expired"),
        pytest.param(timedelta(days=2), id="not yet valid"),
    ],
)
async def test_a_certificate_out_of_its_time_is_used_and_named(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, start: timedelta
) -> None:
    # A browser lets people go on after a warning.
    self_signed(ec_key(), start).store(tmp_path)
    port_s = port_of_its_own()

    async with serving(tmp_path, port_s):
        assert await answers(f"https://{HOST}:{port_s}")

    (warning,) = logged(caplog, "ledfx.https")
    assert "fullchain.pem" in warning.getMessage()


async def test_a_certificate_that_no_browser_can_use_is_named(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    self_signed(ec_key(ec.SECP256K1())).store(tmp_path)

    async with serving(tmp_path, port_of_its_own()):
        pass

    (warning,) = logged(caplog, "ledfx.https")
    assert "fullchain.pem" in warning.getMessage()


async def test_a_look_at_the_certificate_that_fails_stops_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # As when the file is replaced just then.
    GOOD.store(tmp_path)
    port_s = port_of_its_own()
    look = MagicMock(side_effect=ssl.SSLError("no certificate or crl found"))
    monkeypatch.setattr("ledfx.https.trouble_for_browsers", look)
    caplog.set_level("DEBUG", logger="ledfx.https")

    async with serving(tmp_path, port_s) as (_server, ledfx):
        assert await answers(f"https://{HOST}:{port_s}")

    look.assert_called_once()
    ledfx.stop.assert_not_called()
    (said,) = [record for record in caplog.records if record.exc_info]
    assert said.levelname == "DEBUG"


async def test_a_good_certificate_gives_no_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    GOOD.store(tmp_path)
    port_s = port_of_its_own()

    async with serving(tmp_path, port_s):
        assert await answers(f"https://{HOST}:{port_s}")

    assert not [record for record in caplog.records if record.levelno > 20]


@pytest.mark.parametrize("folder", ["", "ssl"])
def test_no_certificate_is_nothing_to_tell(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, folder: str
) -> None:
    (tmp_path / folder).mkdir(exist_ok=True)

    assert get_ssl_certs(str(tmp_path)) is None
    assert not caplog.records


FIRST = self_signed(ec_key())
RENEWED = self_signed(ec_key())
RENEWED_RSA = self_signed(rsa.generate_private_key(65537, 2048))


@pytest.fixture
def looks_often(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ledfx.https.SECONDS_BETWEEN_LOOKS", 0.05)


async def served_at(port_s: int, name: str = HOST) -> str:
    """The certificate that a new connection gets."""
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    _reader, writer = await asyncio.open_connection(
        HOST, port_s, ssl=context, server_hostname=name
    )
    try:
        secured: ssl.SSLObject = writer.get_extra_info("ssl_object")
        der = secured.getpeercert(binary_form=True)
        assert der is not None
        return x509.load_der_x509_certificate(der).public_bytes(PEM).decode()
    finally:
        writer.close()


async def until_served(port_s: int, certificate: Certificate) -> None:
    async with asyncio.timeout(20):
        while await served_at(port_s) != certificate.chain:
            await asyncio.sleep(0.05)


@pytest.mark.usefixtures("looks_often")
@pytest.mark.parametrize("renewed", [RENEWED, RENEWED_RSA], ids=["EC", "RSA"])
async def test_new_connections_get_a_renewed_certificate_and_open_ones_go_on(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, renewed: Certificate
) -> None:
    caplog.set_level("INFO", logger="ledfx.https")
    chain, key = FIRST.store(tmp_path)
    port_s = port_of_its_own()
    context = ssl.create_default_context(cadata=FIRST.chain)
    context.check_hostname = False

    async with (
        serving(tmp_path, port_s),
        aiohttp.ClientSession() as session,
        session.ws_connect(
            f"wss://{HOST}:{port_s}/api/v2/websocket", ssl=context
        ) as socket,
    ):
        client = await greeted(socket)
        assert await served_at(port_s) == FIRST.chain

        chain.write_text(renewed.chain, encoding="ascii")
        key.write_text(renewed.key, encoding="ascii")
        await until_served(port_s, renewed)

        # A client that connects to a name says so in its first message.
        assert await served_at(port_s, "localhost") == renewed.chain
        # LedFx still answers on the websocket from before.
        assert (await client.ask("nonsense", 7))["id"] == 7

    # Twice, if LedFx looked while the key was being written: it reads the files once
    # to see that they are new, and once to use them.
    levels = {r.levelname for r in caplog.records if r.name == "ledfx.https"}
    assert levels == {"INFO"}


async def test_a_stop_ends_the_looks_at_the_certificate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ledfx.https.SECONDS_BETWEEN_LOOKS", 0)
    look = MagicMock()
    monkeypatch.setattr(ServedCertificate, "look_again", look)
    FIRST.store(tmp_path)

    async with serving(tmp_path, port_of_its_own()) as (server, _ledfx):
        await until(lambda: look.called)
        following = server._following_certificate
        assert following is not None
        assert not following.done()

    # Only this task begins a look. One that a thread has begun may still end.
    await until(following.done)


@asynccontextmanager
async def listening_with(certificate: ServedCertificate) -> AsyncIterator[int]:
    """The port of a server that presents this certificate."""
    server = await asyncio.start_server(
        lambda _reader, writer: writer.close(),
        HOST,
        0,
        ssl=certificate.listener_context,
    )
    async with server:
        port: int = server.sockets[0].getsockname()[1]
        yield port


async def test_a_look_between_the_copies_of_the_two_files_is_no_trouble(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    chain, key = FIRST.store(tmp_path)
    certificate = ServedCertificate(str(chain), str(key))
    async with listening_with(certificate) as port:
        chain.write_text(RENEWED.chain, encoding="ascii")
        certificate.look_again()
        assert await served_at(port) == FIRST.chain

        key.write_text(RENEWED.key, encoding="ascii")
        certificate.look_again()
        assert await served_at(port) == RENEWED.chain

    assert not caplog.records


def test_each_copy_gets_its_time_after_the_old_files_were_put_back(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    chain, key = FIRST.store(tmp_path)
    certificate = ServedCertificate(str(chain), str(key))

    for on_disk in (RENEWED.chain, FIRST.chain, RENEWED.chain):
        chain.write_text(on_disk, encoding="ascii")
        certificate.look_again()

    assert not caplog.records


async def test_new_files_with_the_times_and_sizes_of_the_old_are_seen(
    tmp_path: Path,
) -> None:
    chain, key = FIRST.store(tmp_path)
    # Text after the certificate is no part of it. Windows would make two bytes of
    # each line's end, and there are not as many lines in both.
    size = max(len(FIRST.chain), len(RENEWED.chain))
    chain.write_text(FIRST.chain.ljust(size, "\n"), encoding="ascii", newline="\n")
    before = chain.stat()
    certificate = ServedCertificate(str(chain), str(key))
    async with listening_with(certificate) as port:
        chain.write_text(
            RENEWED.chain.ljust(size, "\n"), encoding="ascii", newline="\n"
        )
        key.write_text(RENEWED.key, encoding="ascii")
        for file in (chain, key):
            os.utime(file, ns=(before.st_atime_ns, before.st_mtime_ns))
        assert chain.stat().st_size == before.st_size

        certificate.look_again()

        assert await served_at(port) == RENEWED.chain


def half_copied(chain: Path, key: Path) -> None:
    chain.write_text(RENEWED.chain[:300], encoding="ascii")


def only_one_copied(chain: Path, key: Path) -> None:
    chain.write_text(RENEWED.chain, encoding="ascii")


def both_gone(chain: Path, key: Path) -> None:
    chain.unlink()
    key.unlink()


@pytest.mark.parametrize(
    ("change", "named"),
    [
        (half_copied, ["fullchain.pem"]),
        (only_one_copied, ["privkey.pem"]),
        (without_key, ["privkey.pem"]),
        (both_gone, ["fullchain.pem", "privkey.pem"]),
    ],
)
async def test_files_that_ledfx_cannot_use_change_nothing_and_are_named_once(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    change: Callable[[Path, Path], None],
    named: list[str],
) -> None:
    chain, key = FIRST.store(tmp_path)
    certificate = ServedCertificate(str(chain), str(key))
    async with listening_with(certificate) as port:
        change(chain, key)
        for _ in range(4):
            certificate.look_again()
            assert await served_at(port) == FIRST.chain

        (said,) = [record.getMessage() for record in caplog.records]
        assert all(file in said for file in named)

        chain.write_text(RENEWED.chain, encoding="ascii")
        key.write_text(RENEWED.key, encoding="ascii")
        certificate.look_again()
        assert await served_at(port) == RENEWED.chain


def test_a_new_certificate_out_of_its_time_is_named(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    chain, key = FIRST.store(tmp_path)
    certificate = ServedCertificate(str(chain), str(key))
    expired = self_signed(ec_key(), timedelta(days=-2))
    chain.write_text(expired.chain, encoding="ascii")
    key.write_text(expired.key, encoding="ascii")

    for _ in range(3):
        certificate.look_again()

    assert len(logged(caplog, "ledfx.https")) == 1
