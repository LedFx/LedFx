"""Once LedFx has begun to stop, the lights stay dark and no render thread starts,
whoever asks for an effect. Python waits for such a thread before it exits, so
one of them kept the process running, with the lights on."""

import asyncio
import threading
from collections.abc import Awaitable, Callable
from contextlib import suppress
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray

from ledfx.api.virtual_effects import EffectsEndpoint
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.plugin import PluginConfig
from ledfx.core import LedFxCore
from ledfx.devices.dummy import NoOutput
from ledfx.errors import Conflict
from ledfx.events import Event
from ledfx.integrations.mqtt import MQTT
from ledfx.integrations.mqtt_hass import MQTT_HASS
from ledfx.log_queue import LogQueue
from ledfx.playlists import PlaylistManager
from ledfx.silence_scene import SilenceSceneController
from tests.test_missing_own_virtuals import write_config
from tests.test_utilities.mqtt_message import mqtt_message
from tests.test_utilities.sentences import refused_with
from tests.test_utilities.virtuals_core import cfg
from tests.v1_golden.harness import build_app, replay

STRIP = VirtualId("strip")
RED = {"action": "activate", "type": "single_color", "config": {"color": "#ff0000"}}
DEFAULTS: dict[str, object] = {}
RAINBOW = {"action": "activate", "type": "rainbow", "config": DEFAULTS}
CONFIG = {
    "devices": [
        {"id": STRIP, "type": "dummy", "config": {"name": "Strip", "pixel_count": 8}}
    ],
    "virtuals": [
        {
            "id": STRIP,
            "is_device": STRIP,
            "auto_generated": False,
            "config": {"name": "Strip"},
            "segments": [[STRIP, 0, 7, False]],
            "active": True,
            "effect": {"type": "rainbow", "config": DEFAULTS},
        }
    ],
    "scenes": {
        "red": {"name": "Red", "virtuals": {STRIP: RED}},
        "rainbow": {"name": "Rainbow", "virtuals": {STRIP: RAINBOW}},
    },
    "playlists": {
        "show": {
            "id": "show",
            "name": "Show",
            "items": [
                {"scene_id": "red", "duration_ms": 500},
                {"scene_id": "rainbow", "duration_ms": 500},
            ],
        }
    },
    "silence_scene": {"enabled": True, "scene_id": "red"},
}

Ask = Callable[[LedFxCore], Awaitable[object]]

# Seconds a busy machine gets to start. A test waits only until LedFx runs.
RUNS_WITHIN_S = 10.0


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[NDArray[np.generic]]:
    """The frames the strip was sent."""
    frames: list[NDArray[np.generic]] = []

    def note(_output: NoOutput, frame: NDArray[np.generic]) -> None:
        frames.append(frame.copy())

    monkeypatch.setattr(NoOutput, "send", note)
    return frames


@pytest.fixture
def make_core(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Callable[[dict[str, object]], LedFxCore]:
    """Makes a core that keeps to itself: no network, no audio devices."""
    monkeypatch.setattr(LogQueue, "install", MagicMock())
    for name in (
        "HttpServer",
        "local_players",
        "WLEDDiscovery",
        # The sources are shared by every test.
        "register_enum_source",
    ):
        monkeypatch.setattr(f"ledfx.core.{name}", MagicMock())
    monkeypatch.setattr("ledfx.core.create_monitor", MagicMock(return_value=None))
    # It would open the audio input to listen for silence.
    monkeypatch.setattr(SilenceSceneController, "start_monitoring", MagicMock())

    def make(settings: dict[str, object]) -> LedFxCore:
        write_config(tmp_path, {**CONFIG, **settings})
        return LedFxCore(str(tmp_path), offline_mode=True)

    return make


async def startup_playlist_plays(core: LedFxCore) -> bool:
    """True too when there is none."""
    playing = (await core.playlists.get_state())["active_playlist"]
    return (playing or "") == core.config.startup_playlist_id


def output_threads() -> list[str]:
    """The render threads, and the threads of effects that have their own."""
    return [
        thread.name
        for thread in threading.enumerate()
        if thread.name.startswith(("Virtual: ", "Effect: "))
    ]


def run_and_stop(
    core: LedFxCore,
    monkeypatch: pytest.MonkeyPatch,
    exit_code: int,
    while_stopping: Ask,
    sent: list[NDArray[np.generic]],
) -> None:
    """Runs LedFx for a moment, at least until the strip was lit and the
    startup playlist plays, and stops it. while_stopping runs after the lights
    went dark, when LedFx closes its web server."""
    stops: list[asyncio.Task[None]] = []

    async def stop_once_it_runs() -> None:
        await asyncio.sleep(0.3)
        # If it never does, the test says so once LedFx has stopped.
        with suppress(TimeoutError):
            async with asyncio.timeout(RUNS_WITHIN_S):
                while not any(frame.any() for frame in sent):
                    await asyncio.sleep(0.01)
                while not await startup_playlist_plays(core):
                    await asyncio.sleep(0.01)
        core.stop(exit_code)

    async def start(ssl_certs: object) -> None:
        stops.append(asyncio.create_task(stop_once_it_runs()))

    async def stop() -> None:
        async with asyncio.timeout(5):
            while core.virtuals.get_or_raise(STRIP).active:
                await asyncio.sleep(0.01)
        await while_stopping(core)
        await asyncio.sleep(0.1)  # a frame or two

    monkeypatch.setattr(core.http, "start", start)
    monkeypatch.setattr(core.http, "stop", stop)
    try:
        assert core.start() == exit_code
    finally:
        left = output_threads()
        for virtual in core.virtuals.values():
            virtual.clear_frame()  # or pytest itself would never exit
        core.loop.close()
        asyncio.set_event_loop(None)
    assert left == []


async def next_scene_is_due(core: LedFxCore) -> None:
    assert (await core.playlists.get_state())["active_playlist"] is None
    await asyncio.sleep(0.7)


async def api(core: LedFxCore) -> None:
    body = {"type": "rainbow", "config": DEFAULTS}
    app = build_app(core, [EffectsEndpoint])
    await replay(app, [("POST", f"/api/virtuals/{STRIP}/effects", body)])


async def api_temporary_effect(core: LedFxCore) -> None:
    with refused_with(Conflict, "ledfx_is_stopping"):
        core.virtuals.set_effect(STRIP, "rainbow", cfg({}), fallback=30)


async def api_resume(core: LedFxCore) -> None:
    with pytest.raises(Conflict):
        core.virtuals.set_active(STRIP, True)


async def api_new_virtual(core: LedFxCore) -> None:
    core.virtuals.create_from_config(core.config.virtuals)


async def api_force_color(core: LedFxCore) -> None:
    core.virtuals.force_color(STRIP, "#ff0000")


async def scene(core: LedFxCore) -> None:
    core.scenes.activate("rainbow")


async def playlist(core: LedFxCore) -> None:
    await core.playlists.start("show")
    await asyncio.sleep(0.1)


async def now_playing(core: LedFxCore) -> None:
    core.now_playing._set_effect_on_virtuals([STRIP], "rainbow", {}, 0, "album art")


async def silence_scene(core: LedFxCore) -> None:
    assert core.silence_scene is not None
    await core.silence_scene._activate()


async def mqtt(core: LedFxCore) -> None:
    config = MQTT.config_model().model_validate({"name": "MQTT", "topic": "ledfx"})
    assert isinstance(config, PluginConfig)
    integration = MQTT(core, config, False, None)
    integration._handle_message(MagicMock(), mqtt_message("ledfx/SCENE", b"rainbow"))


async def home_assistant(core: LedFxCore) -> None:
    config = MQTT_HASS.config_model().model_validate({"name": "HA", "topic": "ha"})
    assert isinstance(config, PluginConfig)
    integration = MQTT_HASS(core, config, False, None)
    integration._handle_message(
        MagicMock(), mqtt_message("ha/select/ledfxsceneselect/set", b"Rainbow")
    )


@pytest.mark.parametrize("exit_code", [3, 4], ids=["quit", "restart"])
def test_a_playing_playlist_ends_with_ledfx(
    make_core: Callable[[dict[str, object]], LedFxCore],
    sent: list[NDArray[np.generic]],
    monkeypatch: pytest.MonkeyPatch,
    exit_code: int,
) -> None:
    core = make_core({"startup_playlist_id": "show"})
    stopped_by_ledfx: list[bool] = []

    def note_stop(event: Event) -> None:
        stopped_by_ledfx.append(event._automated)

    core.events.add_listener(note_stop, Event.PLAYLIST_STOPPED)

    run_and_stop(core, monkeypatch, exit_code, next_scene_is_due, sent)

    assert any(frame.any() for frame in sent), "the playlist never lit the strip"
    assert not sent[-1].any()
    # A user's stop would make the silence scene forget the playlist.
    assert stopped_by_ledfx == [True]


def test_a_playlist_that_fails_to_stop_does_not_keep_the_lights_on(
    make_core: Callable[[dict[str, object]], LedFxCore],
    sent: list[NDArray[np.generic]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    core = make_core({"startup_playlist_id": "show"})
    stop_playlist = PlaylistManager.stop

    async def fail_once_ledfx_stops(playlists: PlaylistManager) -> None:
        if core.stopping:
            raise KeyError("show")
        await stop_playlist(playlists)

    monkeypatch.setattr(PlaylistManager, "stop", fail_once_ledfx_stops)

    async def a_scene_is_due(core: LedFxCore) -> None:
        await asyncio.sleep(0.7)

    run_and_stop(core, monkeypatch, 3, a_scene_is_due, sent)

    assert any(frame.any() for frame in sent), "the playlist never lit the strip"
    assert not sent[-1].any()


@pytest.mark.parametrize(
    "ask",
    [
        api,
        api_temporary_effect,
        api_resume,
        api_new_virtual,
        api_force_color,
        scene,
        playlist,
        now_playing,
        silence_scene,
        mqtt,
        home_assistant,
    ],
)
def test_nothing_lights_up_once_ledfx_stops(
    make_core: Callable[[dict[str, object]], LedFxCore],
    sent: list[NDArray[np.generic]],
    monkeypatch: pytest.MonkeyPatch,
    ask: Ask,
) -> None:
    core = make_core({})

    run_and_stop(core, monkeypatch, 3, ask, sent)

    assert any(frame.any() for frame in sent), "the strip was never lit"
    assert not sent[-1].any()
    assert core.config.virtuals[0].effect is not None
    assert core.config.virtuals[0].effect.type == "rainbow"
