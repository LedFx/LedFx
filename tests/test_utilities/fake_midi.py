"""The MIDI ports of a machine, without any."""

import pytest

from ledfx.devices import launchpad_lib


def midi_ports(monkeypatch: pytest.MonkeyPatch, names: list[str] | None) -> None:
    """Make LedFx find MIDI ports with these names, each in and out; None makes
    the search fail."""

    def search(
        midi: launchpad_lib.RtmidiWrap,
        name: str,
        output: bool = True,
        input: bool = True,
        quiet: bool = True,
    ) -> list[int]:
        if names is None:
            raise OSError("no MIDI here")
        return [n for n, port in enumerate(names) if name.lower() in port.lower()]

    monkeypatch.setattr(launchpad_lib.RtmidiWrap, "SearchDevices", search)
