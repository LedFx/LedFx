"""Which Hue bridge answers at an address, asked over real TLS on this computer."""

import asyncio
import hashlib
import json
import socket
import ssl
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from ipaddress import IPv4Address
from pathlib import Path

import pytest
import requests
from aiohttp import web
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from ledfx import hue_bridge
from ledfx.configuration.models import HubLogin
from ledfx.hue_bridge import (
    Area,
    BridgeAccess,
    BridgeIdentity,
    HubTrouble,
    areas_of,
    connected_only_to,
    identity_at,
    new_login,
    takes_login,
)
from ledfx.trouble import TroubleCode
from tests.test_utilities.logged import logged

HERE = "127.0.0.1"
BRIDGE_ID = "001788fffeaabbcc"
OTHER_CERTIFICATE = "0" * 64
AREAS = "/clip/v2/resource/entertainment_configuration"


@dataclass
class Bridge:
    port: int
    # The SHA-256 of its certificate.
    certificate: str
    # What it answers to /api/config.
    config: str = json.dumps({"name": "Hue Bridge", "bridgeid": BRIDGE_ID.upper()})
    login_status: int = 200
    areas: str = '{"data": []}'
    # Seconds between the two halves of what it answers.
    pause: float = 0
    # The path and login of each request it got.
    requests: list[tuple[str, str | None]] = field(default_factory=list)


def own_certificate(tmp_path: Path) -> tuple[ssl.SSLContext, str]:
    """As a bridge has: signed by itself, for its id and not for its address."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, BRIDGE_ID)])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(hours=1))
        .not_valid_after(now + timedelta(hours=1))
        .sign(key, hashes.SHA256())
    )
    both = tmp_path / "bridge.pem"
    both.write_bytes(
        certificate.public_bytes(serialization.Encoding.PEM)
        + key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(both)
    der = certificate.public_bytes(serialization.Encoding.DER)
    return context, hashlib.sha256(der).hexdigest()


@pytest.fixture
async def bridge(tmp_path: Path) -> AsyncIterator[Bridge]:
    context, certificate = own_certificate(tmp_path)

    async def answer(request: web.Request) -> web.StreamResponse:
        login = request.headers.get("hue-application-key")
        bridge.requests.append((request.path, login))
        if request.path == AREAS:
            return web.Response(status=bridge.login_status, text=bridge.areas)
        if request.path == "/auth/v1":
            # Where a redirect leads, everything is accepted.
            return web.Response(
                status=bridge.login_status, headers={"Location": "/api/config"}
            )
        text = bridge.config.encode()
        response = web.StreamResponse()
        await response.prepare(request)
        await response.write(text[:20])
        await asyncio.sleep(bridge.pause)
        await response.write(text[20:])
        return response

    app = web.Application()
    app.router.add_route("*", "/{path:.*}", answer)
    runner = web.AppRunner(app)
    await runner.setup()
    listening = socket.create_server((HERE, 0))
    bridge = Bridge(listening.getsockname()[1], certificate)
    await web.SockSite(runner, listening, ssl_context=context).start()
    yield bridge
    await runner.cleanup()


@pytest.mark.parametrize(
    ("answer", "login"),
    [
        (
            [{"success": {"username": "me", "clientkey": "00ff"}}],
            HubLogin(username="me", clientkey="00ff"),
        ),
        ([{"error": {"type": 101, "description": "link button not pressed"}}], None),
    ],
)
async def test_a_bridge_makes_a_login_once_its_button_is_pressed(
    bridge: Bridge, answer: object, login: HubLogin | None
) -> None:
    bridge.config = json.dumps(answer)
    made = await new_login(HERE, bridge.port, certificate=bridge.certificate)
    assert made == login
    assert bridge.requests == [("/api", None)]


@pytest.mark.parametrize(
    "answer",
    [
        '[{"error": {"type": 7, "description": "invalid value"}}]',
        '[{"success": {"username": "s3cret"}}]',
        '[{"success": {"username": "", "clientkey": "00"}}]',
        "[]",
        "{}",
        "<html>A router</html>",
    ],
)
async def test_a_bridge_that_makes_no_login(bridge: Bridge, answer: str) -> None:
    bridge.config = answer
    with pytest.raises(HubTrouble) as trouble:
        await new_login(HERE, bridge.port, certificate=bridge.certificate)
    assert trouble.value.code is TroubleCode.REFUSED
    assert "s3cret" not in str(trouble.value)


async def test_only_the_bridge_that_was_asked_first_is_paired_with(
    bridge: Bridge,
) -> None:
    with pytest.raises(HubTrouble):
        await new_login(HERE, bridge.port, certificate=OTHER_CERTIFICATE)
    assert bridge.requests == []


async def test_a_bridge_says_its_id_and_shows_its_certificate(bridge: Bridge) -> None:
    identity = await identity_at(HERE, bridge.port)
    assert identity == BridgeIdentity(BRIDGE_ID, bridge.certificate)
    assert bridge.requests == [("/api/config", None)]


@pytest.mark.parametrize(
    ("said", "name"),
    [
        ("Hue Bridge", "Hue Bridge"),
        (" Küche 💡\n", "Küche 💡"),
        ("Hall\x1b[31m\u202e\x00", "Hall[31m"),
        ("\u200b \t", ""),
        ("x" * 500, "x" * 64),
        ("\ud83d", ""),
        (["Hall"], ""),
        (None, ""),
    ],
)
async def test_the_name_of_a_bridge_is_fit_to_show(
    bridge: Bridge, said: object, name: str
) -> None:
    bridge.config = json.dumps({"name": said, "bridgeid": BRIDGE_ID})
    assert (await identity_at(HERE, bridge.port)).name == name


async def test_an_answer_can_come_in_pieces(bridge: Bridge) -> None:
    bridge.pause = 0.1
    identity = await identity_at(HERE, bridge.port)
    assert identity.bridge_id == BRIDGE_ID


async def test_an_endless_answer_is_not_a_bridge(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hue_bridge, "_MOST_BYTES", 30)
    with pytest.raises(HubTrouble) as trouble:
        await identity_at(HERE, bridge.port)
    assert trouble.value.code is TroubleCode.NOT_THIS_SERVICE


@pytest.mark.parametrize("is_the_bridge", [True, False])
async def test_a_blocking_request_goes_to_the_certificate_alone(
    bridge: Bridge, monkeypatch: pytest.MonkeyPatch, is_the_bridge: bool
) -> None:
    # Whoever answers for a proxy isn't the bridge.
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    certificate = bridge.certificate if is_the_bridge else OTHER_CERTIFICATE

    def ask() -> int:
        with connected_only_to(certificate) as session:
            return session.get(
                f"https://{HERE}:{bridge.port}/auth/v1",
                headers={"hue-application-key": "me"},
                timeout=5,
                verify=False,
            ).status_code

    if is_the_bridge:
        assert await asyncio.to_thread(ask) == 200
        assert bridge.requests == [("/auth/v1", "me")]
    else:
        with pytest.raises(requests.exceptions.SSLError):
            await asyncio.to_thread(ask)
        assert bridge.requests == []


def access_with(certificate: str | None) -> BridgeAccess:
    return BridgeAccess(
        host=HERE,
        address=IPv4Address(HERE),
        certificate=certificate,
        username="me",
        clientkey="key-of-the-bridge",
        application_id=None,
    )


def test_an_access_is_made_in_two_places() -> None:
    """Each takes it from what is stored together. See BridgeAccess before you add
    another."""
    package = Path(hue_bridge.__file__).parent
    makers = [
        path.relative_to(package).as_posix()
        for path in sorted(package.rglob("*.py"))
        for _ in range(path.read_text(encoding="utf-8").count(" BridgeAccess("))
    ]
    assert makers == ["devices/hue.py", "hubs.py"]


async def test_an_unknown_bridge_gets_no_login(bridge: Bridge) -> None:
    with pytest.raises(ValueError):
        await takes_login(access_with(None), bridge.port)
    assert bridge.requests == []


def test_no_login_is_in_the_text_of_an_access() -> None:
    access = access_with(None)
    assert "me" not in repr(access).replace("name", "")
    assert "key-of-the-bridge" not in repr(access)
    without = access.without_login()
    assert (without.username, without.clientkey) == (None, None)


async def test_a_bridge_with_another_certificate_gets_no_login(bridge: Bridge) -> None:
    with pytest.raises(HubTrouble) as trouble:
        await takes_login(access_with(OTHER_CERTIFICATE), bridge.port)
    assert trouble.value.code is TroubleCode.NOT_THIS_SERVICE
    assert bridge.requests == []


@pytest.mark.parametrize(
    "config",
    [
        "<html>A router</html>",
        "[]",
        "{}",
        '{"bridgeid": 1788}',
        '{"bridgeid": "N/A"}',
        '{"bridgeid": "001788fffeaabbcc and more"}',
    ],
)
async def test_what_is_not_a_bridge(bridge: Bridge, config: str) -> None:
    bridge.config = config
    with pytest.raises(HubTrouble) as trouble:
        await identity_at(HERE, bridge.port)
    assert trouble.value.code is TroubleCode.NOT_THIS_SERVICE


@pytest.mark.parametrize(("status", "taken"), [(200, True), (401, False), (403, False)])
async def test_whether_a_login_is_taken(
    bridge: Bridge, status: int, taken: bool
) -> None:
    bridge.login_status = status
    answer = await takes_login(access_with(bridge.certificate), bridge.port)
    assert answer is taken
    assert bridge.requests == [("/auth/v1", "me")]


@pytest.mark.parametrize("status", [302, 429, 503])
async def test_an_error_says_nothing_about_the_login(
    bridge: Bridge, status: int
) -> None:
    bridge.login_status = status
    with pytest.raises(HubTrouble) as trouble:
        await takes_login(access_with(bridge.certificate), bridge.port)
    assert trouble.value.code is TroubleCode.OTHER


def area(area_id: str, name: str, status: str, lights: int, channels: int) -> object:
    """What a bridge says of one, shortened."""
    return {
        "id": area_id,
        "type": "entertainment_configuration",
        "metadata": {"name": name},
        "status": status,
        "locations": {"service_locations": [{"equalization_factor": 1}] * lights},
        "channels": [{"channel_id": n} for n in range(channels)],
    }


async def test_a_bridge_lists_its_areas(bridge: Bridge) -> None:
    areas = [
        area("one", "Lounge", "active", 2, 6),
        area("two", "Hall", "inactive", 1, 1),
    ]
    bridge.areas = json.dumps({"errors": [], "data": areas})
    listed = await areas_of(access_with(bridge.certificate), bridge.port)
    assert listed == [
        Area("one", "Lounge", light_count=2, channel_count=6, is_active=True),
        Area("two", "Hall", light_count=1, channel_count=1, is_active=False),
    ]
    assert bridge.requests == [(AREAS, "me")]


async def test_an_area_that_can_not_be_read_hides_no_other(
    bridge: Bridge, caplog: pytest.LogCaptureFixture
) -> None:
    areas = [{"id": "one"}, area("two", "Hall", "inactive", 1, 1), "three"]
    bridge.areas = json.dumps({"data": areas})
    listed = await areas_of(access_with(bridge.certificate), bridge.port)
    assert [known.id for known in listed] == ["two"]
    without_settings, _ = logged(caplog, "ledfx.hue_bridge")
    for setting in ("metadata", "locations", "channels", "status"):
        assert setting in without_settings.getMessage()


async def test_many_areas_are_a_long_answer(bridge: Bridge) -> None:
    areas = [area(str(n), "x" * 100, "inactive", 10, 20) for n in range(100)]
    bridge.areas = json.dumps({"data": areas})
    assert len(bridge.areas) > hue_bridge._MOST_BYTES
    assert len(await areas_of(access_with(bridge.certificate), bridge.port)) == 100


@pytest.mark.parametrize(
    ("status", "areas", "code"),
    [
        (403, "{}", TroubleCode.WRONG_LOGIN),
        (401, "{}", TroubleCode.WRONG_LOGIN),
        (200, "<html>", TroubleCode.OTHER),
        (200, '{"data": {}}', TroubleCode.OTHER),
        (503, '{"errors": [{"description": "busy"}]}', TroubleCode.OTHER),
    ],
)
async def test_a_bridge_that_lists_no_areas(
    bridge: Bridge, status: int, areas: str, code: TroubleCode
) -> None:
    bridge.login_status, bridge.areas = status, areas
    with pytest.raises(HubTrouble) as trouble:
        await areas_of(access_with(bridge.certificate), bridge.port)
    assert trouble.value.code is code


async def test_only_a_known_bridge_is_asked_for_its_areas(bridge: Bridge) -> None:
    with pytest.raises(ValueError):
        await areas_of(access_with(None), bridge.port)
    with pytest.raises(HubTrouble):
        await areas_of(access_with(OTHER_CERTIFICATE), bridge.port)
    assert bridge.requests == []


async def test_nothing_listens() -> None:
    with socket.create_server((HERE, 0)) as gone:
        port = gone.getsockname()[1]
    with pytest.raises(HubTrouble) as trouble:
        await identity_at(HERE, port)
    assert trouble.value.code is TroubleCode.NO_ANSWER


async def test_a_silent_one_is_not_waited_for(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hue_bridge, "TIMEOUT_S", 0.2)
    with (
        socket.create_server((HERE, 0)) as silent,
        pytest.raises(HubTrouble) as trouble,
    ):
        await identity_at(HERE, silent.getsockname()[1])
    assert trouble.value.code is TroubleCode.NO_ANSWER
