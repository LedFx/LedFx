"""A password or token in a setting reaches neither LedFx's log nor a crash
report. The settings that hold one are marked Secret."""

import asyncio
import io
import json
import logging
import sys
import threading
import urllib.request
from collections.abc import Iterator, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Annotated
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest
import requests
import sentry_sdk
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from sentry_sdk.envelope import Envelope
from sentry_sdk.transport import HttpTransport
from typing_extensions import override

from ledfx.__main__ import setup_logging
from ledfx.api.device import DeviceEndpoint
from ledfx.api.log import LogEndpoint
from ledfx.api.v2.core.registry import load_plugin_registries
from ledfx.configuration.fields import Secret, secret_fields
from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION, Step
from ledfx.configuration.models import (
    DeviceEntry,
    EffectEntry,
    IntegrationEntry,
    LedFxConfig,
    VirtualConfig,
    VirtualEntry,
)
from ledfx.configuration.paths import get_log_file_location
from ledfx.configuration.plugin import PluginConfig
from ledfx.configuration.store import ConfigStore
from ledfx.core import LedFxCore
from ledfx.crash_reports import start_crash_reports, stop_crash_reports
from ledfx.devices import Device, NetworkedDevice
from ledfx.devices.nanoleaf import NanoleafDevice, put_tcp_frame
from ledfx.effects.single_color import SingleColorEffect
from ledfx.integrations import Integration
from ledfx.log_queue import LogQueue
from tests.test_utilities.device_context import device_context
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.logged import logged
from tests.test_utilities.ports import port_of_its_own
from tests.test_utilities.virtuals_core import install_virtuals

# In every dummy secret. Hex, as the Hue's client key must be.
MARK = "5ec2e75ec2e7"

_LOGGER = logging.getLogger("ledfx.tests.secrets")


class Panel(BaseHTTPRequestHandler):
    """A Nanoleaf that answers its info, and takes any other request."""

    def do_GET(self) -> None:
        body = json.dumps(
            {
                "model": "NL22",
                "panelLayout": {
                    "layout": {"positionData": [{"x": 0, "y": 0, "panelId": 1}]}
                },
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_PUT(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.send_response(204)
        self.end_headers()

    @override
    def log_message(self, format: str, *args: object) -> None:
        """Keep quiet."""


@pytest.fixture
def panel_port(request: pytest.FixtureRequest) -> Iterator[int]:
    """The port of a Panel, or of the class a test names as its parameter."""
    panel: type[Panel] = getattr(request, "param", Panel)
    server = ThreadingHTTPServer(("127.0.0.1", 0), panel)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    yield server.server_port
    server.shutdown()
    server.server_close()


class RedirectingPanel(Panel):
    """A Nanoleaf whose every answer is to ask the same again."""

    @override
    def do_GET(self) -> None:
        self.send_response(302)
        self.send_header("Location", self.path)
        self.send_header("Content-Length", "0")
        self.end_headers()

    @override
    def do_PUT(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.do_GET()


@pytest.fixture
def reports(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """What a release would send for a user who agreed to crash reports, as JSON."""
    sent: list[str] = []

    def keep(_sender: HttpTransport, envelope: Envelope) -> None:
        for item in envelope.items:
            sent.append(json.dumps(json.loads(item.get_bytes())))

    monkeypatch.setenv("IS_RELEASE", "true")
    monkeypatch.setattr(HttpTransport, "capture_envelope", keep)
    with sentry_sdk.isolation_scope():
        start_crash_reports()
        yield sent
        stop_crash_reports()


@pytest.fixture
def log_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """The log file of a LedFx started with -vv, which logs the most."""
    root = logging.getLogger()
    handlers = list(root.handlers)
    levels = {
        logger: logger.level
        for logger in (
            root,
            *(
                logging.getLogger(name)
                for name in ("aiohttp.access", "zeroconf", "lifx", "PIL", "urllib3")
            ),
        )
    }
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    setup_logging(logging.DEBUG, str(tmp_path))
    yield Path(get_log_file_location(str(tmp_path)))
    for handler in [h for h in root.handlers if h not in handlers]:
        root.removeHandler(handler)
        handler.close()
    for logger, level in levels.items():
        logger.setLevel(level)


# --- a whole LedFx ----------------------------------------------------------

# The settings each type that holds a secret needs besides it. A new such type
# must be added here: test_every_type_with_a_secret_is_started.
SETTINGS: dict[str, dict[str, object]] = {
    "hue": {
        "name": "Hue",
        "ip_address": "127.0.0.1",
        "group_name": "Zone",
        "pixel_count": 1,
    },
    "nanoleaf": {"name": "Leaf", "ip_address": "127.0.0.1"},
    "mqtt": {"name": "MQTT", "ip_address": "127.0.0.1", "topic": "ledfx", "port": 9},
    "mqtt_hass": {"name": "HA", "ip_address": "127.0.0.1", "port": 9},
    "music_assistant": {"name": "MA", "ip_address": "127.0.0.1", "port": 9},
}


def secret_types(registry: type[Device | Integration]) -> dict[str, set[str]]:
    """The types of registry with a setting marked Secret, and those settings."""
    load_plugin_registries()
    return {
        name: secrets
        for name, cls in registry.registry().items()
        if (secrets := secret_fields(cls.config_model()))
    }


def entries(
    registry: type[Device | Integration], panel_port: int
) -> list[dict[str, object]]:
    """Three stored entries of each type that holds a secret: one that loads,
    one with a value that doesn't fit, and one with a secret that doesn't."""
    stored: list[dict[str, object]] = []
    for name, secrets in secret_types(registry).items():
        good = {**SETTINGS[name], **dict.fromkeys(secrets, MARK * 2)}
        if name == "nanoleaf":
            good["port"] = panel_port
        for kind, config in {
            "good": good,
            "damaged": {"name": None, **{k: v for k, v in good.items() if k != "name"}},
            "damaged-secret": {**good, **{secret: [MARK] for secret in secrets}},
        }.items():
            entry: dict[str, object] = {
                "id": f"{name}-{kind}",
                "type": name,
                "config": config,
            }
            if registry is Integration:
                entry["active"] = True
            stored.append(entry)
    return stored


def test_every_type_with_a_secret_is_started() -> None:
    assert {*secret_types(Device), *secret_types(Integration)} == set(SETTINGS)


async def log_stream(core: LedFxCore, until: str) -> list[str]:
    """What GET /api/log sends a client, up to the message with until in it."""
    app = web.Application()
    app.router.add_get("/api/log", LogEndpoint(core).get)
    messages: list[str] = []
    async with (
        TestClient(TestServer(app)) as client,
        client.ws_connect("/api/log") as socket,
        asyncio.timeout(10),
    ):
        while not messages or until not in messages[-1]:
            messages.append(await socket.receive_str())
    return messages


def test_a_running_ledfx_tells_no_secret(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    panel_port: int,
    log_file: Path,
    reports: list[str],
) -> None:
    for name in (
        "init_image_cache",
        "local_players",
        "WLEDDiscovery",
        # The sources are shared by every test.
        "register_enum_source",
    ):
        monkeypatch.setattr(f"ledfx.core.{name}", MagicMock())
    http = MagicMock(start=AsyncMock(), stop=AsyncMock())
    monkeypatch.setattr("ledfx.core.HttpServer", MagicMock(return_value=http))
    (tmp_path / "config.json").write_text(
        json.dumps(
            {
                "schema_version": CURRENT_SCHEMA_VERSION,
                "crash_reports": True,
                "check_for_updates": False,
                "find_devices": False,
                "devices": entries(Device, panel_port),
                "integrations": entries(Integration, panel_port),
            }
        )
    )
    core = LedFxCore(str(tmp_path))

    streamed: list[str] = []

    async def run() -> None:
        await core.async_start()
        leaf = core.devices.get("nanoleaf-good")
        assert isinstance(leaf, Device)
        with pytest.raises(ValueError) as refused:
            await core.devices.add_new_device(
                "nanoleaf",
                {
                    "name": "None",
                    "ip_address": "127.0.0.2",
                    "port": port_of_its_own(),  # where nobody answers
                    "auth_token": MARK,
                },
            )
        assert isinstance(refused.value.__cause__, aiohttp.ClientError)
        core.devices.update_device_config(leaf, {"auth_token": MARK * 3})
        await asyncio.sleep(0.5)
        _LOGGER.error("Something broke: %s", leaf.config)
        streamed.extend(await log_stream(core, until="Something broke"))
        await core.async_stop(4)

    try:
        core.loop.run_until_complete(run())
    except RuntimeError as stopped:
        # async_stop stops the loop under run_until_complete.
        assert "Event loop stopped" in str(stopped)
    finally:
        core.thread_executor.shutdown()
        core.loop.close()
        asyncio.set_event_loop(None)

    log = log_file.read_text()
    assert "nanoleaf-good" in log
    assert MARK not in log
    assert any("id='nanoleaf-good'" in message for message in streamed)
    assert [message for message in streamed if MARK in message] == []
    assert any("test_secrets_stay_private, run" in report for report in reports)
    assert [report for report in reports if MARK in report] == []


# --- the parts --------------------------------------------------------------


def test_a_setting_marked_secret_is_not_in_the_text_of_its_config() -> None:
    load_plugin_registries()
    model = Integration.registry()["mqtt"].config_model()
    config = model.model_validate({**SETTINGS["mqtt"], "password": MARK})

    assert MARK not in f"{config} {config!r}"
    assert "password='**********'" in repr(config)
    assert "topic='ledfx'" in repr(config)
    assert config.as_dict()["password"] == MARK
    # An empty one says that there is none.
    assert "password=''" in repr(model.model_validate(SETTINGS["mqtt"]))


def test_a_misspelt_secret_is_not_in_the_text_of_its_config() -> None:
    """The config keeps a setting it doesn't know: it may be a secret."""
    load_plugin_registries()
    mqtt = Integration.registry()["mqtt"].config_model()
    config = mqtt.model_validate({**SETTINGS["mqtt"], "passwrod": MARK})
    assert "passwrod='**********'" in repr(config)
    assert MARK not in f"{config} {config!r}"

    without_secrets = SingleColorEffect.config_model()
    assert "shade='red'" in repr(without_secrets.model_validate({"shade": "red"}))


@pytest.mark.parametrize("entry", [DeviceEntry, IntegrationEntry])
def test_the_text_of_a_stored_entry_leaves_its_settings_out(
    entry: type[DeviceEntry | IntegrationEntry],
) -> None:
    stored = entry(id="leaf", type="nanoleaf", config={"auth_token": MARK})
    assert str(stored).startswith("id='leaf' type='nanoleaf'")
    assert MARK not in f"{stored} {stored!r}"


def test_the_text_of_a_config_error_leaves_the_value_out() -> None:
    class Config(PluginConfig):
        port: int
        token: Annotated[str, Secret()]

    with pytest.raises(ValueError) as refused:
        Config.model_validate({"token": MARK})
    assert "port" in str(refused.value)
    assert MARK not in f"{refused.value} {refused.value!r}"

    entry = {"id": "leaf", "config": {"auth_token": MARK}}
    with pytest.raises(ValueError) as refused:
        LedFxConfig.model_validate({"devices": [entry]})
    assert "devices.0.type" in str(refused.value)
    assert MARK not in f"{refused.value} {refused.value!r}"


def test_a_failed_migration_does_not_quote_the_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    log_file: Path,
    reports: list[str],
) -> None:
    def broken(raw: dict[str, object]) -> dict[str, object]:
        raise ValueError(f"can't read {raw['integrations']}")

    monkeypatch.setattr("ledfx.configuration.migrations.MIGRATIONS", [Step(99, broken)])
    (tmp_path / "config.json").write_text(json.dumps({"integrations": MARK}))

    store = ConfigStore.load(str(tmp_path))

    # Both name the error and its place.
    for text in (str(store.error), log_file.read_text()):
        assert "ValueError" in text
        assert "test_secrets_stay_private.py" in text
        assert MARK not in text
    assert MARK not in "".join(reports)
    assert reports


@pytest.mark.parametrize("panel_port", [RedirectingPanel], indirect=True)
async def test_an_error_of_a_nanoleaf_has_no_token(panel_port: int) -> None:
    """aiohttp's error for too many redirects quotes the URL, token and all."""
    settings = {**SETTINGS["nanoleaf"], "port": panel_port, "auth_token": MARK}
    config = NanoleafDevice.Config.model_validate(settings)
    device = NanoleafDevice(device_context(), config)
    with (
        patch.object(NetworkedDevice, "async_initialize", AsyncMock()),
        pytest.raises(ValueError) as failed,
    ):
        await device.async_initialize()
    await device.async_shutdown()
    assert MARK not in repr(failed.value)

    async with aiohttp.ClientSession() as session:
        assert await put_tcp_frame(session, device.url(MARK), "") == 302


def test_the_log_has_no_urls_of_requests(log_file: Path, panel_port: int) -> None:
    """A Hue bridge and a Nanoleaf take their key in the path."""
    requests.get(f"http://127.0.0.1:{panel_port}/api/{MARK}", timeout=5)
    assert MARK not in log_file.read_text()


async def test_no_library_logs_what_could_be_secret_in_a_url(
    log_file: Path, reports: list[str]
) -> None:
    """In the message, its arguments, an error and a traceback."""
    console = io.StringIO()
    for handler in logging.getLogger().handlers:
        if type(handler) is logging.StreamHandler:
            handler.setStream(console)
    library = logging.getLogger("some.library")
    library.info("Connecting to %s", f"ws://me:{MARK}@first/sendspin")
    library.info(f"Connecting to ws://second/{MARK}")
    log_queue = LogQueue(asyncio.get_running_loop())
    log_queue.install()
    try:
        raise RuntimeError(f"url='ws://third/{MARK}?token={MARK}'")
    except RuntimeError as error:
        library.exception("Lost //me:%s@host/fourth: %s", MARK, error)
    log_queue.remove()
    sentry_sdk.capture_message(f"See http://host/fifth#{MARK}")

    log = log_file.read_text()
    with log_queue.reader() as records:
        streamed = records.get_nowait()
    failed, noticed = reports
    for text in (log, console.getvalue()):
        assert "ws://first/sendspin" in text
        assert "ws://second/<...>" in text
        assert MARK not in text
    for text in (failed, noticed):
        assert "//host" not in text
        assert MARK not in text
    assert "RuntimeError" in failed
    for text in (log, str(streamed.msg)):
        assert "RuntimeError" in text
        assert "url='ws://third/<...>'" in text
        assert "//host/fourth" in text
        assert MARK not in text


@pytest.mark.parametrize(
    ("url", "shown"),
    [
        ("ws://{}/sendspin?token={}", "ws://{}/sendspin"),
        ("ws://me:{1}@{0}/sendspin", "ws://{}/sendspin"),
        ("ws://{}/{}/sendspin", "ws://{}/<...>"),
        ("ws://{}//{}", "ws://{}/<...>"),
        ("ws://{}/ma//{}", "ws://{}/<...>"),
        ("ws://{}/ma {}/sendspin", "ws://{}/<...>"),
        ("ws://{}/sendspin;token={}", "ws://{}/sendspin"),
        # It can no longer be set, but an older LedFx may have stored it.
        ("ws://{}/{}@host/sendspin", "ws://<...>host/sendspin"),
    ],
)
async def test_a_sendspin_server_that_refuses_the_login_leaves_none_in_the_log(
    log_file: Path, reports: list[str], url: str, shown: str
) -> None:
    stream_module = pytest.importorskip("ledfx.sendspin.stream")

    async def refuse(_request: web.Request) -> web.Response:
        return web.Response(status=401)

    app = web.Application()
    app.router.add_get("/{path:.*}", refuse)
    async with TestServer(app) as server:
        address = f"127.0.0.1:{server.port}"
        stream = stream_module.SendspinAudioStream(
            config={"server_url": url.format(address, MARK)},
            callback=print,
            instance_id="test",
        )
        stream.start()
        try:
            async with asyncio.timeout(15):
                # The attempt that failed, and the wait for the next one.
                while log_file.read_text().count("WSServerHandshakeError") < 2:
                    await asyncio.sleep(0.01)
        finally:
            await asyncio.to_thread(stream.close)
    _LOGGER.error("Something broke")

    log = log_file.read_text()
    [report] = reports
    assert f"Connecting to Sendspin server at {shown.format(address)}" in log
    assert "401" in log
    assert MARK not in log
    assert "ledfx.sendspin.stream, close" in report
    assert address not in report
    assert MARK not in report


async def test_a_changed_device_is_logged_without_its_settings(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    request = MagicMock()
    request.json = AsyncMock(return_value={"config": {"auth_token": MARK}})

    ledfx = MagicMock()
    ledfx.devices.get.return_value.log_name = "Leaf (leaf)"

    await DeviceEndpoint(ledfx).put("leaf", request)

    [line] = logged(caplog, "ledfx.api.device", logging.DEBUG)
    assert "Leaf (leaf)" in line.getMessage() and "auth_token" in line.getMessage()
    assert MARK not in caplog.text


def test_a_changed_effect_is_logged_without_its_settings(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The address of an image can hold a login or token."""
    effect = SingleColorEffect(MagicMock(), {})
    caplog.set_level(logging.DEBUG)

    effect.update_config({"color": "#5ec2e7"})

    [line] = logged(caplog, "ledfx.effects", logging.DEBUG)
    assert "'color'" in line.getMessage()
    assert "5ec2e7" not in caplog.text


def test_a_loaded_virtual_is_logged_without_its_effects(
    caplog: pytest.LogCaptureFixture,
) -> None:
    image = EffectEntry(type="image", config={"image_source": f"me:{MARK}@h/a.png"})
    entry = VirtualEntry(id="wall", config=VirtualConfig(name="Wall"), effect=image)
    caplog.set_level(logging.DEBUG)

    install_virtuals(fake_ledfx()).virtuals.create_from_config([entry])

    lines = logged(caplog, "ledfx.virtuals", logging.DEBUG)
    assert any("wall" in line.getMessage() for line in lines)
    assert MARK not in caplog.text


def test_a_crash_report_has_no_local_variables(reports: list[str]) -> None:
    def connect(settings: Mapping[str, str]) -> None:
        raise RuntimeError("boom")

    try:
        connect({"auth_token": MARK})
    except RuntimeError:
        _LOGGER.exception("Could not connect")
    [report] = reports
    assert '"function": "connect"' in report
    assert MARK not in report


async def test_a_crash_report_has_no_urls_of_requests(
    reports: list[str], panel_port: int
) -> None:
    url = f"http://127.0.0.1:{panel_port}/api/v1/{MARK}"
    async with aiohttp.ClientSession() as session, session.get(url) as response:
        await response.read()
    await asyncio.to_thread(requests.get, url, timeout=5)
    await asyncio.to_thread(lambda: urllib.request.urlopen(url, timeout=5).read())
    _LOGGER.error("Something broke")
    [report] = reports
    assert MARK not in report


async def test_a_crash_report_has_no_request_body(reports: list[str]) -> None:
    async def add(request: web.Request) -> web.Response:
        await request.json()
        _LOGGER.error("Something broke")
        return web.Response()

    app = web.Application()
    app.router.add_post("/api/integrations", add)
    async with TestClient(TestServer(app)) as client:
        await client.post(
            "/api/integrations", json={"type": "mqtt", "config": {"password": MARK}}
        )
    [report] = reports
    assert "test_secrets_stay_private, add" in report
    assert MARK not in report
