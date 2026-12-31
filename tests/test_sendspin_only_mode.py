"""LEDFX_SENDSPIN_ONLY=1: LedFx uses Sendspin inputs and nothing of the
machine's own audio or media."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from ledfx.configuration.models import AudioConfig
from ledfx.core import LedFxCore
from ledfx.effects import audio as audio_module
from ledfx.log_queue import LogQueue
from ledfx.sendspin import SENDSPIN_AVAILABLE
from tests.test_utilities.audio_core import no_stream_is_open
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.sentences import key_of


class Started(Exception):
    """Ends a core's start once its audio device monitor would run."""


@pytest.mark.parametrize("only", [False, True])
def test_a_core_in_only_mode_leaves_desktop_media_and_devices_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, only: bool
) -> None:
    monkeypatch.setattr(LogQueue, "install", MagicMock())
    monkeypatch.setattr("ledfx.core.SENDSPIN_ONLY", only)
    server = MagicMock(start=AsyncMock())
    monkeypatch.setattr("ledfx.core.HttpServer", MagicMock(return_value=server))
    for name in (
        "init_image_cache",
        "IntegrationManager",
        "WLEDDiscovery",
        # The sources are shared by every test.
        "register_enum_source",
    ):
        monkeypatch.setattr(f"ledfx.core.{name}", MagicMock())
    desktop = {
        name: MagicMock()
        for name in (
            "local_players",
            "create_monitor",
        )
    }
    for name, stand_in in desktop.items():
        monkeypatch.setattr(f"ledfx.core.{name}", stand_in)
    monkeypatch.setattr(LedFxCore, "open_ui", MagicMock(side_effect=Started))
    core = LedFxCore(str(tmp_path), offline_mode=True)
    try:
        with pytest.raises(Started):
            core.loop.run_until_complete(core.async_start(open_ui=True))
        started = {name: stand_in.called for name, stand_in in desktop.items()}
        assert started == dict.fromkeys(desktop, not only)
    finally:
        core.thread_executor.shutdown()
        core.loop.close()
        asyncio.set_event_loop(None)


@pytest.mark.skipif(
    not SENDSPIN_AVAILABLE, reason="Sendspin needs Python 3.12+ and aiosendspin"
)
@pytest.mark.parametrize(
    ("saved_name", "opened"), [("ALSA: Mic", 0), ("", 0), ("SENDSPIN: test", 1)]
)
def test_only_mode_opens_nothing_in_place_of_a_saved_local_input(
    monkeypatch: pytest.MonkeyPatch,
    saved_name: str,
    opened: int,
) -> None:
    streams = MagicMock()
    monkeypatch.setattr("ledfx.sendspin.stream.SendspinAudioStream", streams)
    monkeypatch.setattr("ledfx.audio_devices.SENDSPIN_ONLY", True)
    monkeypatch.setattr(audio_module, "SENDSPIN_ONLY", True)
    monkeypatch.setattr(audio_module, "sd", None)
    monkeypatch.setattr("ledfx.audio_devices.SENDSPIN_SERVERS", {"test": {}})
    no_stream_is_open(monkeypatch)
    core = fake_ledfx({"sendspin_always_on": False})
    # Index 0 is the Sendspin server now; it was the microphone when saved.
    core.config.audio = AudioConfig(audio_device=0, audio_device_name=saved_name)

    core.audio_service.subscribe(MagicMock())

    assert streams.call_count == opened
    problem = key_of(core.audio_service.input_problem())
    assert problem == (None if opened else "audio_input_not_sendspin")
