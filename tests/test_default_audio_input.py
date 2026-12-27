"""Which input LedFx takes when none is chosen, and the one it adds on a Mac."""

import subprocess
import sys

import pytest

from ledfx import audio_devices
from ledfx.effects import audio
from ledfx.effects.audio import SYSTEM_AUDIO, PortAudioDevices


def device(name: str, channels: int = 2) -> audio.PortAudioDevice:
    return {
        "name": name,
        "hostapi": 0,
        "max_input_channels": channels,
        "default_samplerate": 48000.0,
    }


SPEAKERS = device("Speakers", channels=0)
MICROPHONE = device("Microphone")
WHAT_THE_MAC_PLAYS = device(SYSTEM_AUDIO, channels=1)


def default_of(
    monkeypatch: pytest.MonkeyPatch,
    *devices: audio.PortAudioDevice,
    default_input: int = -1,
    default_output: int = -1,
) -> str | None:
    """The name of the input that LedFx takes of these."""
    listed = PortAudioDevices(
        ({"name": "Host"},), devices, default_input, default_output
    )
    monkeypatch.setattr(audio_devices, "_portaudio_devices", listed)
    index = audio_devices.default_device_index()
    return None if index is None else devices[index]["name"]


def test_what_the_default_output_plays_comes_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    others, wanted = device("Headset [Loopback]"), device("Speakers [Loopback]")
    devices = (SPEAKERS, MICROPHONE, others, wanted)
    name = default_of(monkeypatch, *devices, default_input=1, default_output=0)
    assert name == wanted["name"]


@pytest.mark.parametrize(
    ("in_the_app", "expected"),
    [(True, WHAT_THE_MAC_PLAYS), (False, MICROPHONE)],
)
def test_the_mac_app_takes_what_the_mac_plays(
    monkeypatch: pytest.MonkeyPatch,
    in_the_app: bool,
    expected: audio.PortAudioDevice,
) -> None:
    """A terminal can't ask for the permission, and would hear nothing."""
    monkeypatch.setattr(audio_devices, "currently_frozen", lambda: in_the_app)
    devices = (SPEAKERS, MICROPHONE, WHAT_THE_MAC_PLAYS)
    name = default_of(monkeypatch, *devices, default_input=1, default_output=0)
    assert name == expected["name"]


def test_then_the_default_input(monkeypatch: pytest.MonkeyPatch) -> None:
    devices = (device("Line in"), MICROPHONE, SPEAKERS)
    name = default_of(monkeypatch, *devices, default_input=1, default_output=2)
    assert name == MICROPHONE["name"]


def test_then_the_first_input(monkeypatch: pytest.MonkeyPatch) -> None:
    assert default_of(monkeypatch, SPEAKERS, MICROPHONE) == MICROPHONE["name"]


def test_or_none(monkeypatch: pytest.MonkeyPatch) -> None:
    assert default_of(monkeypatch, SPEAKERS, default_output=0) is None


def test_sounddevice_comes_after_what_it_needs_to_find() -> None:
    code = """
import sys
import audio_hotplug
import loopback

steps = []
audio_hotplug.add_loopback = lambda name: steps.append(name)
loopback.use_own_portaudio = lambda: steps.append("own PortAudio")


class Finder:
    @staticmethod
    def find_spec(name, path, target=None):
        if name == "sounddevice":
            steps.append(name)
            raise ImportError("no PortAudio here")


sys.meta_path.insert(0, Finder)
from ledfx.effects.audio import SYSTEM_AUDIO

assert steps == [SYSTEM_AUDIO, "own PortAudio", "sounddevice"], steps
"""
    subprocess.run([sys.executable, "-c", code], check=True, timeout=60)
