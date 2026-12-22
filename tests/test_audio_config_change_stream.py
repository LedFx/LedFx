"""A config change opens the audio stream only if something wants it (#2273).

Something wants the stream when an effect listens, or when Sendspin's
always-on is set and a Sendspin server is the chosen device. The fake loop
runs nothing by itself (tests/test_utilities/fake_loop.py).
"""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.effects.audio import AudioInputSource
from ledfx.events import AudioDeviceChangeEvent, Event
from tests.test_utilities.audio_core import (
    MICROPHONE,
    SENDSPIN,
    FakeOpens,
    a_core,
    a_source_nothing_listens_to,
    an_effect_callback,
    opened_by,
    wait_out_the_idle_window,
)


@pytest.fixture
def opens(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeOpens]:
    """No stream is open, and activate is faked."""
    fake = FakeOpens()
    with opened_by(fake, "activate", monkeypatch):
        yield fake


def test_an_audio_config_change_with_always_on_and_a_microphone_opens_nothing(
    opens: FakeOpens,
) -> None:
    """The issue's case: always-on is set but a microphone is chosen, so
    nothing wants the stream. Before, the change opened the microphone and
    nothing closed it again."""
    core = a_core(always_on=True, audio=MICROPHONE)
    a_source_nothing_listens_to(core)
    opened_before = len(opens.devices)

    core.audio_service.apply_audio_config(
        core.config.audio.model_copy(update={"delay_ms": 10})
    )
    wait_out_the_idle_window(core)

    assert len(opens.devices) == opened_before
    assert not AudioInputSource._audio_stream_active


@pytest.mark.parametrize("always_on", [False, True], ids=["always-on-off", "always-on"])
def test_a_device_choice_with_nothing_listening_opens_nothing(
    opens: FakeOpens, always_on: bool
) -> None:
    """select_device does not reconcile always-on, so before, a device
    choice left the stream open with always-on off too."""
    core = a_core(always_on=always_on, audio=MICROPHONE)
    a_source_nothing_listens_to(core)
    opened_before = len(opens.devices)

    core.audio_service.select_device(1)
    wait_out_the_idle_window(core)

    assert len(opens.devices) == opened_before
    assert not AudioInputSource._audio_stream_active


class DeviceChanges:
    """Listens for the audio input device changed event."""

    def __init__(self, core: MagicMock) -> None:
        self.names: list[str] = []
        core.events.add_listener(self.heard, Event.AUDIO_INPUT_DEVICE_CHANGED)

    def heard(self, event: AudioDeviceChangeEvent) -> None:
        self.names.append(event.audio_input_device_name)


@pytest.mark.usefixtures("opens")
def test_a_device_choice_with_nothing_listening_still_reports_the_change() -> None:
    """Home Assistant's audio device select shows the device from this
    event. It fired when the choice opened the stream; it must fire when
    nothing opens."""
    core = a_core(always_on=False, audio=MICROPHONE)
    a_source_nothing_listens_to(core)
    changes = DeviceChanges(core)

    core.audio_service.select_device(1)
    core.loop.run_ready()

    assert changes.names == ["ALSA: loopback"]


def test_a_device_choice_with_an_effect_listening_opens_the_new_device(
    opens: FakeOpens,
) -> None:
    core = a_core(always_on=False, audio=MICROPHONE)
    core.audio_service.subscribe(an_effect_callback)
    core.loop.run_ready()

    core.audio_service.select_device(1)
    wait_out_the_idle_window(core)

    assert opens.devices[-1] == 1
    assert AudioInputSource._audio_stream_active


def test_an_audio_config_change_with_always_on_and_sendspin_opens_the_stream(
    opens: FakeOpens,
) -> None:
    core = a_core(always_on=True, audio=SENDSPIN)
    core.config.sendspin_always_on = False
    a_source_nothing_listens_to(core)
    core.config.sendspin_always_on = True

    core.audio_service.apply_audio_config(
        core.config.audio.model_copy(update={"delay_ms": 10})
    )
    wait_out_the_idle_window(core)

    assert opens.devices[-1] == 2
    assert AudioInputSource._audio_stream_active


def test_a_config_change_on_an_open_stream_nothing_wants_arms_the_idle_stop(
    opens: FakeOpens, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stream open with nothing listening and no stop armed closes once
    the idle window after a config change has passed."""
    core = a_core(always_on=False, audio=MICROPHONE)
    a_source_nothing_listens_to(core)
    stream = MagicMock()
    monkeypatch.setattr(AudioInputSource, "_stream", stream)
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", True)
    source = core.audio_service.source
    assert source is not None

    source.update_config_in_turn({"min_volume": 0.4})
    wait_out_the_idle_window(core)

    stream.close.assert_called_once_with()
    assert not AudioInputSource._audio_stream_active
