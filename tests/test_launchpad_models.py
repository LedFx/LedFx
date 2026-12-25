"""Which Launchpad LedFx takes the MIDI ports for, and what the red and green
ones show: Launchpad S and Launchpad Mini (Mk1 and Mk2)."""

import os
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from supriya_midi import MidiIn, MidiOut, RtMidiAPI, RtMidiError, RtMidiErrorType

import ledfx.devices.launchpad_lib as launchpad
from ledfx.devices.launchpad import LaunchpadModel, attached_launchpad, open_launchpad


class Ports:
    """The MIDI ports of this computer: supriya_midi's MidiOut and MidiIn."""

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
        patch.object(launchpad, "get_compiled_apis", return_value=one_api),
        patch.object(launchpad, "MidiOut", ports),
        patch.object(launchpad, "MidiIn", ports),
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
        patch.object(launchpad, "get_compiled_apis", return_value=both),
        patch.object(launchpad, "MidiOut", midi_out),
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
        patch.object(launchpad, "get_compiled_apis", return_value=alsa),
        patch.object(launchpad, "MidiOut") as midi_out,
        patch.object(launchpad, "MidiIn") as midi_in,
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
    the column on the right, then the row on top. It is a supriya_midi MidiOut."""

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
        return {led: color for led, color in enumerate(shown) if color != (0, 0)}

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
        color = (velocity & 3, velocity >> 4 & 3)
        copy, clear = velocity & 4, velocity & 8
        if self.next_led < 80:
            self.buffers[self.updated][self.next_led] = color
            if copy or clear:
                other = self.buffers[1 - self.updated]
                other[self.next_led] = color if copy else (0, 0)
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


@pytest.mark.parametrize(
    "error_type", [RtMidiErrorType.DRIVER_ERROR, RtMidiErrorType.WARNING]
)
@pytest.mark.parametrize(
    "pad", [launchpad.LaunchpadMk2, launchpad.LaunchpadLPX, launchpad.LaunchpadS]
)
def test_a_frame_that_midi_does_not_send_is_told(
    pad: type[launchpad.LaunchpadBase], error_type: RtMidiErrorType
) -> None:
    """Windows reports a Launchpad that is gone as a driver error, and Linux as a
    warning. LedFx connects again only when it hears of it."""
    leds = MagicMock(spec=MidiOut)
    leds.send_message.side_effect = RtMidiError("gone", error_type)
    opened = pad()
    opened.midi.devOut = leds
    assert not opened.flush(np.zeros((81, 3)), False, False)


@pytest.mark.parametrize("while_opening", [True, False])
def test_an_error_on_the_thread_of_the_midi_input_is_only_logged(
    caplog: pytest.LogCaptureFixture, while_opening: bool
) -> None:
    """An exception there ends LedFx."""

    def overrun(port: int = 0) -> None:
        on_error = midi.set_error_callback.call_args.args[0]
        error = (RtMidiErrorType.WARNING, "MIDI input buffer overrun", None)
        with ThreadPoolExecutor(1) as thread:
            thread.submit(on_error, *error).result()

    with patch.object(launchpad, "MidiIn", spec=MidiIn) as midi_in:
        midi = midi_in.return_value
        midi.get_port_name.return_value = "Launchpad S"
        if while_opening:
            midi.open_port.side_effect = overrun
        assert launchpad.open_midiinput(0) == (midi, "Launchpad S")
    midi.open_port.assert_called_once_with(0)
    if not while_opening:
        overrun()
    assert "MIDI input buffer overrun" in caplog.text


def test_a_midi_input_that_does_not_open_is_told() -> None:
    def fail(port: int) -> None:
        on_error = midi.set_error_callback.call_args.args[0]
        on_error(RtMidiErrorType.DRIVER_ERROR, "error creating port", None)

    with patch.object(launchpad, "MidiIn", spec=MidiIn) as midi_in:
        midi = midi_in.return_value
        midi.open_port.side_effect = fail
        assert not launchpad.RtmidiWrap().OpenInput(0)


def test_the_midi_system_without_devices_is_not_asked() -> None:
    """RtMidi's dummy has no ports, and writes to the console when it is asked."""
    asked = MagicMock(return_value=Ports(["Launchpad S"]))
    with (
        patch.object(
            launchpad, "get_compiled_apis", return_value=[RtMidiAPI.RTMIDI_DUMMY]
        ),
        patch.object(launchpad, "MidiOut", asked),
        patch.object(launchpad, "MidiIn", asked),
    ):
        assert launchpad.RtmidiWrap().SearchDevices("Launchpad S") == []
    asked.assert_not_called()
