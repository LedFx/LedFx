"""Which Launchpad LedFx takes the MIDI ports for, and what the red and green
ones show: Launchpad S and Launchpad Mini (Mk1 and Mk2)."""

import os
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest

import ledfx.devices.launchpad_lib as launchpad
from ledfx.devices.launchpad import LaunchpadModel, attached_launchpad, open_launchpad


class Ports:
    """The MIDI ports of this computer: rtmidi's MidiOut and MidiIn."""

    def __init__(self, names: list[str]) -> None:
        self.names = names

    def __call__(self, api: int) -> "Ports":
        return self

    def get_ports(self) -> list[str]:
        return self.names


@contextmanager
def midi_ports(names: list[str]) -> Generator[None, None, None]:
    ports = Ports(["Midi Through:Midi Through Port-0 14:0", *names])
    one_api = list(launchpad.RtmidiWrap.apis)[:1]
    with (
        patch.object(launchpad.rtmidi, "get_compiled_api", return_value=one_api),
        patch.object(launchpad.rtmidi, "MidiOut", ports),
        patch.object(launchpad.rtmidi, "MidiIn", ports),
    ):
        yield


def test_jack_is_not_asked_where_alsa_has_the_ports() -> None:
    """Without a JACK server, each question writes to the console."""
    api = {name: number for number, name in launchpad.RtmidiWrap.apis.items()}
    asked: list[int] = []

    def midi_out(number: int) -> Ports:
        asked.append(number)
        return Ports(["Launchpad S:Launchpad S MIDI 1 20:0"])

    both = [api["Linux ALSA"], api["Jack Client"]]
    with (
        patch.object(launchpad.rtmidi, "get_compiled_api", return_value=both),
        patch.object(launchpad.rtmidi, "MidiOut", midi_out),
        patch.object(launchpad, "ALSA_SEQUENCER", os.devnull),
    ):
        assert launchpad.RtmidiWrap().SearchDevices("Launchpad S", input=False) == [0]
    assert asked == [api["Linux ALSA"]]


def test_alsa_is_not_asked_without_its_midi_system(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """In a container, each question writes to the console, for each kind of Launchpad."""
    alsa = [n for n, name in launchpad.RtmidiWrap.apis.items() if name == "Linux ALSA"]
    with (
        patch.object(launchpad.rtmidi, "get_compiled_api", return_value=alsa),
        patch.object(launchpad.rtmidi, "MidiOut") as midi_out,
        patch.object(launchpad.rtmidi, "MidiIn") as midi_in,
        patch.object(launchpad, "ALSA_SEQUENCER", str(tmp_path / "seq")),
        patch.object(launchpad, "_told", set()),
        caplog.at_level("INFO", logger=launchpad.__name__),
    ):
        assert launchpad.RtmidiWrap().SearchDevices("Launchpad S") == []
        assert launchpad.RtmidiWrap().SearchDevices("Launchpad Mini") == []
    midi_out.assert_not_called()
    midi_in.assert_not_called()
    [record] = caplog.records
    assert record.levelname == "INFO"
    assert "No MIDI on this computer" in record.message


def attached(names: list[str]) -> LaunchpadModel | None:
    with midi_ports(names):
        return attached_launchpad()


RED_GREEN = launchpad.LaunchpadS
MINI_MK3 = launchpad.LaunchpadMiniMk3


@pytest.mark.parametrize(
    ("ports", "name", "pad"),
    [
        (["Launchpad Mini:Launchpad Mini MIDI 1 20:0"], "Launchpad Mini", RED_GREEN),
        # One with another device ID, which its bootloader can give it.
        (
            ["Launchpad Mini 4:Launchpad Mini 4 MIDI 1 20:0"],
            "Launchpad Mini",
            RED_GREEN,
        ),
        (["Launchpad S:Launchpad S MIDI 1 20:0"], "Launchpad S", RED_GREEN),
        (
            [
                "Launchpad Mini MK3:Launchpad Mini MK3 LPMiniMK3 DA 28:0",
                "Launchpad Mini MK3:Launchpad Mini MK3 LPMiniMK3 MI 28:1",
            ],
            "Launchpad Mini Mk3",
            MINI_MK3,
        ),
        (
            [
                "Launchpad Mini MK3:Launchpad Mini MK3 MIDI 1 28:0",
                "Launchpad Mini MK3:Launchpad Mini MK3 MIDI 2 28:1",
            ],
            "Launchpad Mini Mk3",
            MINI_MK3,
        ),
        (
            ["LPMiniMK3 MIDI 1", "MIDIOUT2 (LPMiniMK3 MIDI) 2"],
            "Launchpad Mini Mk3",
            MINI_MK3,
        ),
    ],
    ids=["Mini", "Mini with an ID", "S", "Mini Mk3", "numbered Mini Mk3", "Windows"],
)
def test_a_launchpad_is_known_by_its_port_names(
    ports: list[str], name: str, pad: type[launchpad.LaunchpadBase]
) -> None:
    found = attached(ports)
    assert found is not None
    assert (found.name, type(found.pad)) == (name, pad)


def test_a_port_of_something_else_is_no_launchpad() -> None:
    assert attached(["Launchkey Mini:Launchkey Mini MIDI 1 20:0"]) is None


class RedGreenPads:
    """The LEDs of a Launchpad with red and green ones, as Novation's
    Launchpad Programmer's Reference (2012) describes them: 8 rows of 8, then
    the column on the right, then the row on top. It is an rtmidi MidiOut."""

    def __init__(self) -> None:
        self._reset()

    def _reset(self) -> None:
        self.buffers = [[(0, 0)] * 80, [(0, 0)] * 80]
        self.shown = 0
        self.updated = 0
        self.next_led = 0

    def lit(self) -> dict[int, tuple[int, int]]:
        """The red and the green of each LED that is on, 0 to 3."""
        shown = self.buffers[self.shown]
        return {led: colour for led, colour in enumerate(shown) if colour != (0, 0)}

    def send_message(self, message: list[int]) -> None:
        status, first, second = message
        if status == 0x92:
            self._set_next_led(first)
            self._set_next_led(second)
            return
        self.next_led = 0
        assert (status, first) == (0xB0, 0), f"not in the reference: {message}"
        if second == 0:
            self._reset()
            return
        assert second & 0b1100010 == 0b0100000, f"not in the reference: {message}"
        self.shown = second & 1
        self.updated = second >> 2 & 1
        if second & 0b10000:
            self.buffers[self.updated] = list(self.buffers[self.shown])

    def _set_next_led(self, velocity: int) -> None:
        colour = (velocity & 3, velocity >> 4 & 3)
        copy, clear = velocity & 4, velocity & 8
        if self.next_led < 80:
            self.buffers[self.updated][self.next_led] = colour
            if copy or clear:
                other = self.buffers[1 - self.updated]
                other[self.next_led] = colour if copy else (0, 0)
        self.next_led += 1

    def close_port(self) -> None:
        pass


def test_a_launchpad_mini_shows_each_frame() -> None:
    leds = RedGreenPads()
    with (
        midi_ports(["Launchpad Mini:Launchpad Mini MIDI 1 20:0"]),
        patch.object(launchpad, "open_midioutput", return_value=(leds, "")),
        patch.object(launchpad, "open_midiinput", return_value=(RedGreenPads(), "")),
    ):
        mini = open_launchpad()

    # LedFx's rows go from the bottom to the top, with 9 pixels in each.
    frame = np.zeros((81, 3))
    frame[0] = (255, 0, 0)  # bottom left of the grid
    frame[63] = (0, 255, 0)  # top left of the grid
    frame[8] = (255, 255, 0)  # bottom of the right column
    frame[72] = (130, 0, 0)  # left of the top row
    assert mini.pad.flush(frame, False, False)
    assert leds.lit() == {56: (3, 0), 0: (0, 3), 71: (3, 3), 72: (2, 0)}

    frame[:] = 0
    frame[1] = (0, 0, 255)  # it has no blue
    frame[2] = (0, 130, 0)
    assert mini.pad.flush(frame, False, False)
    assert leds.lit() == {58: (0, 2)}
    mini.pad.Close()
