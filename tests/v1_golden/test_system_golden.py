"""Goldens for v1's system routes: info, updates, power, notifications, the
log, clients and serial ports. Pausing is in the virtuals' goldens."""

import datetime
import json
import sys
from datetime import UTC
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import serial.tools.list_ports

from ledfx.api import RestEndpoint
from ledfx.api.check_for_updates import CheckLedFxUpdatesEndPoint
from ledfx.api.clients import ClientEndpoint
from ledfx.api.com_ports import InfoEndpoint as ComPortsEndpoint
from ledfx.api.info import InfoEndpoint
from ledfx.api.log import LogEndpoint
from ledfx.api.notification import NotifyEndpoint
from ledfx.api.power import InfoEndpoint as PowerEndpoint
from ledfx.api.websocket import WebsocketConnection
from ledfx.events import ClientSyncEvent
from ledfx.messages import Message
from ledfx.silence_scene import SilenceSceneController
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.v1_requests import call_v1
from tests.v1_golden.harness import (
    Raw,
    Step,
    build_app,
    check,
    golden_names,
    replay,
    updating,
)

ENDPOINTS: tuple[type[RestEndpoint], ...] = (
    InfoEndpoint,
    CheckLedFxUpdatesEndPoint,
    PowerEndpoint,
    NotifyEndpoint,
    LogEndpoint,
    ClientEndpoint,
    ComPortsEndpoint,
)
INFO, UPDATES, POWER = "/api/info", "/api/check_for_updates", "/api/power"
NOTIFY, LOG, CLIENTS = "/api/notify", "/api/log", "/api/clients"

SCENARIOS: dict[str, list[Step]] = {
    "info": [("GET", INFO, None)],
    "power": [
        ("POST", POWER, {}),
        ("POST", POWER, {"action": "restart", "timeout": 5}),
        ("POST", POWER, {"action": "shutdown", "timeout": 3600}),
        ("POST", POWER, {"action": None, "timeout": None}),
        ("POST", POWER, {"action": "explode"}),
        ("POST", POWER, {"timeout": 3601}),
        ("POST", POWER, {"timeout": -1}),
        ("POST", POWER, {"timeout": True}),
        ("POST", POWER, {"timeout": 1.5}),
        ("POST", POWER, Raw("{not json")),
        ("POST", POWER, Raw("[1]")),
    ],
    "notify": [
        ("PUT", NOTIFY, {"title": "Hello", "text": "world"}),
        ("PUT", NOTIFY, {"title": 1, "text": ["a"]}),
        ("PUT", NOTIFY, {"text": "world"}),
        ("PUT", NOTIFY, {"title": "Hello"}),
        ("PUT", NOTIFY, Raw("{not json")),
    ],
    # One line a second for each client, so what follows an accepted one is
    # refused.
    "log": [
        ("POST", LOG, {"text": 5}),
        ("POST", LOG, {}),
        ("POST", LOG, {"text": " \n\u00e9 "}),
        ("POST", LOG, Raw("{not json")),
        ("POST", LOG, {"text": "  caf\u00e9\n" + "x" * 300}),
        ("POST", LOG, {"text": "again"}),
        ("POST", LOG, {"text": ""}),
    ],
    "clients": [
        ("GET", CLIENTS, None),
        ("POST", CLIENTS, {"action": "sync", "client_id": "a"}),
        ("POST", CLIENTS, {"action": "sync"}),
        ("POST", CLIENTS, {}),
        ("POST", CLIENTS, {"action": "bogus"}),
        ("POST", CLIENTS, Raw("{not json")),
    ],
    "comports": [("GET", "/api/comports", None)],
}


class Icon(MagicMock):
    HAS_NOTIFICATION = True


@pytest.fixture
def ledfx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """A fake core with a tray icon, one client and two serial ports."""
    monkeypatch.delenv("IS_RELEASE", raising=False)
    monkeypatch.delenv("GITHUB_SHA", raising=False)
    monkeypatch.setattr("ledfx.api.info.PROJECT_VERSION", "9.8.7")
    monkeypatch.setattr("ledfx.api.info.SENDSPIN_AVAILABLE", True)
    monkeypatch.setattr("ledfx.api.info.FLAC_AVAILABLE", True)
    monkeypatch.setattr("ledfx.nowplaying.local_players.PLATFORMS", (sys.platform,))
    monkeypatch.setattr("time.time", lambda: 1000.0)
    monkeypatch.setattr(
        WebsocketConnection,
        "client_metadata",
        {
            "c1": {
                "ip": "10.0.0.7",
                "name": "Phone",
                "type": "controller",
                "device_id": "d1",
                "connected_at": 1000.5,
            }
        },
    )
    monkeypatch.setattr(
        serial.tools.list_ports,
        "comports",
        lambda: [SimpleNamespace(device="/dev/ttyUSB0"), SimpleNamespace(device="")],
    )
    core = fake_ledfx({"silence_scene": {"enabled": True, "scene_id": "quiet"}})
    core.config_dir = str(tmp_path)
    core.http.base_url = "http://10.0.0.2:8888"
    core.icon = Icon()
    core.silence_scene = SilenceSceneController(core)
    return core


def effects_of(ledfx: MagicMock) -> dict[str, list[object]]:
    """What the requests made LedFx do."""
    stops = ledfx.loop.call_later.call_args_list
    assert all(call.args[1] is ledfx.stop for call in stops)
    fired = [call.args[0] for call in ledfx.events.fire_event.call_args_list]
    return {
        "stops": [[call.args[0], call.args[2]] for call in stops],
        "notified": [list(call.args) for call in ledfx.icon.notify.call_args_list],
        "synced": [
            event.client_id for event in fired if isinstance(event, ClientSyncEvent)
        ],
    }


async def check_scenario(ledfx: MagicMock, name: str, steps: list[Step]) -> None:
    records = await replay(build_app(ledfx, ENDPOINTS), steps)
    check("system", name, [*records, effects_of(ledfx)])


@pytest.mark.parametrize("name", sorted(SCENARIOS))
async def test_v1_system_is_unchanged(name: str, ledfx: MagicMock) -> None:
    await check_scenario(ledfx, name, SCENARIOS[name])


async def test_v1_info_is_unchanged_in_a_release_in_safe_mode(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("IS_RELEASE", "True")
    monkeypatch.setenv("GITHUB_SHA", "abc1234")
    ledfx.config_store.error = "config.json is not valid JSON"
    ledfx.config.dev_mode = True
    ledfx.silence_scene = None  # not created yet
    await check_scenario(ledfx, "info_release", SCENARIOS["info"])


async def test_v1_info_says_that_a_save_failed(ledfx: MagicMock) -> None:
    ledfx.config_store.not_saved = Message("changes_not_saved_disk_full", "It is full.")
    _, body = await call_v1(InfoEndpoint(ledfx), "GET")
    assert body["config_error"] == "It is full."


async def test_v1_notify_is_unchanged_without_a_tray_icon(ledfx: MagicMock) -> None:
    icon, ledfx.icon = ledfx.icon, None
    records = await replay(
        build_app(ledfx, ENDPOINTS),
        [("PUT", NOTIFY, {"title": "Hello", "text": "world"})],
    )
    check("system", "notify_no_icon", records)
    icon.notify.assert_not_called()


# --- updates ------------------------------------------------------------------


def release(tag: str) -> bytes:
    """GitHub's answer about a release of three days ago."""
    published = datetime.datetime.now(UTC) - datetime.timedelta(days=3, hours=1)
    answer = {
        "tag_name": tag,
        "published_at": published.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "html_url": f"https://github.com/LedFx/LedFx/releases/tag/{tag}",
    }
    return json.dumps(answer).encode()


UPDATE_ANSWERS: dict[str, bytes | OSError] = {
    "updates_available": release("v99.0.0"),
    "updates_none": release("v3.0.0"),
    "updates_offline": OSError("no network"),
}


@pytest.mark.parametrize("name", sorted(UPDATE_ANSWERS))
async def test_v1_updates_are_unchanged(
    name: str, ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("IS_RELEASE", "true")
    # A candidate would ask a second time.
    monkeypatch.setattr("ledfx.updates.PROJECT_VERSION", "3.0.0")
    ledfx.config.check_for_updates = True
    download = MagicMock(side_effect=[UPDATE_ANSWERS[name]])
    monkeypatch.setattr("ledfx.updates.download_from_github", download)
    await check_scenario(ledfx, name, [("GET", UPDATES, None)])


async def test_v1_updates_are_unchanged_in_a_build_that_is_no_release(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    download = MagicMock()
    monkeypatch.setattr("ledfx.updates.download_from_github", download)
    await check_scenario(ledfx, "updates_no_release", [("GET", UPDATES, None)])
    download.assert_not_called()


def test_every_golden_has_a_scenario() -> None:
    if not updating():
        assert golden_names("system") == {
            *SCENARIOS,
            *UPDATE_ANSWERS,
            "info_release",
            "notify_no_icon",
            "updates_no_release",
        }
