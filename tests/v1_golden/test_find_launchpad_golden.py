"""v1 goldens for Launchpad discovery: what /api/find_launchpad answers.

Recorded before the search was shared with v2; every later change must keep
these bytes. Regenerate with:

    LEDFX_UPDATE_GOLDENS=1 uv run pytest tests/v1_golden -q
"""

import pytest

from ledfx.api.find_launchpad import FindLaunchpadDevicesEndpoint
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_midi import midi_ports
from tests.v1_golden.harness import Step, build_app, check, golden_names, replay

FIND: list[Step] = [("GET", "/api/find_launchpad", None)]

# The names of the MIDI ports that the machine has.
SCENARIOS = {
    "none": ["Midi Through"],
    "one_with_pad_groups": ["LPX DAW", "LPX MIDI"],
    "one_without_pad_groups": ["Launchpad Pro Standalone Port"],
    "two": ["LPX DAW", "LPX MIDI", "Launchpad Mk2"],
}


@pytest.mark.parametrize("name", sorted(SCENARIOS))
async def test_v1_find_launchpad_is_unchanged(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    midi_ports(monkeypatch, SCENARIOS[name])
    app = build_app(fake_ledfx(), (FindLaunchpadDevicesEndpoint,))
    check("find_launchpad", name, await replay(app, FIND))


async def test_v1_find_launchpad_reports_a_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    midi_ports(monkeypatch, None)
    app = build_app(fake_ledfx(), (FindLaunchpadDevicesEndpoint,))
    check("find_launchpad", "failure", await replay(app, FIND))


def test_every_golden_has_a_scenario() -> None:
    assert golden_names("find_launchpad") == {*SCENARIOS, "failure"}
