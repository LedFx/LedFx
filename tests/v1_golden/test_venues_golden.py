"""v1 goldens for the venues family.

Recorded before the VenueManager raised domain errors. Regenerate with:

    LEDFX_UPDATE_GOLDENS=1 uv run pytest tests/v1_golden -q
"""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.api import RestEndpoint
from ledfx.api.venue import VenueEndpoint
from ledfx.api.venue_override import VenueOverrideEndpoint
from ledfx.api.venues import VenuesEndpoint
from ledfx.api.virtual import VirtualEndpoint
from ledfx.venues import VenueManager
from tests.test_utilities.virtuals_core import enter_safe_mode, running_core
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
    VenuesEndpoint,
    VenueEndpoint,
    VenueOverrideEndpoint,
    VirtualEndpoint,
)

A = "/api/venues"
STAGE = f"{A}/ven_0000000001"
OVERRIDE = f"{STAGE}/override"
GRADIENT = "linear-gradient(90deg, #00ff00 0%, #ff00ff 100%)"
NEW_STAGE: Step = ("POST", A, {"name": "Stage", "rows": 1, "cols": 2})
NEW_BAR: Step = ("POST", A, {"name": "Bar", "rows": 1, "cols": 1})


def member(action: str, virtual_id: object, venue: str = STAGE) -> Step:
    return ("PUT", venue, {"action": action, "virtual_id": virtual_id})


ADD_BIRD = member("add_virtual", "dj bird")

SCENARIOS: dict[str, list[Step]] = {
    "create": [
        ("GET", A, None),
        ("POST", A, {"name": "Main Stage"}),
        ("POST", A, {"name": "Main Stage", "rows": 1, "cols": 2}),
        ("POST", A, {"name": 5, "rows": 1, "cols": 1}),
        ("POST", A, {"rows": 1}),
        ("POST", A, {"name": ""}),
        ("POST", A, {"name": "Big", "rows": 17}),
        ("POST", A, {"name": "Text", "rows": "abc"}),
        ("POST", A, Raw("{")),
        ("GET", A, None),
        ("GET", f"{A}/ven_0000000002", None),
        ("GET", f"{A}/ghost", None),
    ],
    "change": [
        NEW_STAGE,
        ("PUT", STAGE, {"name": "Hall"}),
        ("PUT", STAGE, {"name": 5}),
        ("PUT", STAGE, {}),
        (
            "PUT",
            STAGE,
            {"color_pads": {"pads": [{"color": "red"}, {"gradient": GRADIENT}]}},
        ),
        ("PUT", STAGE, {"color_pads": {"rows": 2, "cols": 2, "pads": [{}]}}),
        ("PUT", STAGE, {"color_pads": {"rows": 1, "cols": 1, "pads": [{}]}}),
        ("PUT", STAGE, {"color_pads": {"rows": 1}}),
        ("PUT", STAGE, {"color_pads": {"rows": 0}}),
        ("PUT", STAGE, {"color_pads": {"pads": [{"color": "nosuch"}]}}),
        ("PUT", STAGE, {"color_pads": {"pads": 5}}),
        ("PUT", STAGE, {"color_pads": 5}),
        ("PUT", STAGE, {"action": "nosuch", "name": "Yard"}),
        ("PUT", STAGE, Raw("{")),
        ("PUT", f"{A}/ghost", {"name": "Hall"}),
        ("DELETE", STAGE, None),
        ("DELETE", STAGE, None),
    ],
    "members": [
        NEW_STAGE,
        NEW_BAR,
        ADD_BIRD,
        ADD_BIRD,
        member("add_virtual", "dj bird", f"{A}/ven_0000000002"),
        member("add_virtual", "ghost"),
        member("add_virtual", None),
        member("add_virtual", "dj bird", f"{A}/ghost"),
        member("remove_virtual", "mirror"),
        member("remove_virtual", None),
        member("remove_virtual", "dj bird"),
        member("remove_virtual", "dj bird", f"{A}/ghost"),
        ADD_BIRD,
        ("DELETE", "/api/virtuals/dj%20bird", None),
        ("GET", A, None),
    ],
    "override": [
        NEW_STAGE,
        ADD_BIRD,
        ("POST", OVERRIDE, {"pad_index": 0}),
        ("POST", OVERRIDE, {"pad_index": "1"}),
        ("POST", OVERRIDE, {"pad_index": 2}),
        ("POST", OVERRIDE, {"pad_index": -1}),
        ("POST", OVERRIDE, {"pad_index": "x"}),
        ("POST", OVERRIDE, {}),
        ("POST", OVERRIDE, Raw("{")),
        ("POST", f"{A}/ghost/override", {"pad_index": 0}),
        ("DELETE", OVERRIDE, None),
        ("DELETE", OVERRIDE, None),
        ("DELETE", f"{A}/ghost/override", None),
    ],
    "changes_while_a_pad_is_on": [
        NEW_STAGE,
        ADD_BIRD,
        ("POST", OVERRIDE, {"pad_index": 0}),
        member("add_virtual", "mirror"),
        ("PUT", STAGE, {"color_pads": {"rows": 1, "cols": 1, "pads": [{}]}}),
        member("add_virtual", "matrix"),
        ("POST", OVERRIDE, {"pad_index": 0}),
        member("remove_virtual", "mirror"),
        ("DELETE", OVERRIDE, None),
        member("add_virtual", "mirror"),
        ("POST", OVERRIDE, {"pad_index": 0}),
        ("DELETE", STAGE, None),
    ],
}

# After a venue with the member "dj bird" is there.
SAFE_MODE: list[Step] = [
    ("POST", A, {"name": "New"}),
    ("PUT", STAGE, {"name": "Hall"}),
    member("add_virtual", "mirror"),
    member("remove_virtual", "dj bird"),
    ("DELETE", STAGE, None),
    ("PUT", f"{A}/ghost", {"name": "Hall"}),
    ("DELETE", f"{A}/ghost", None),
    ("POST", OVERRIDE, {"pad_index": 0}),
    ("DELETE", OVERRIDE, None),
]


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for core in running_core(monkeypatch):
        core.venues = VenueManager(core)
        yield core


async def _replay(ledfx: MagicMock, steps: list[Step]) -> list[object]:
    """Each answer, then the colour each virtual is overridden with."""
    app = build_app(ledfx, ENDPOINTS)
    records: list[object] = []
    for step in steps:
        records += await replay(app, [step])
        overrides = {v.id: v._color_override for v in ledfx.virtuals.values()}
        records.append({"overrides": {k: c for k, c in overrides.items() if c}})
    return records


@pytest.mark.parametrize("name", SCENARIOS)
async def test_venues_golden(ledfx: MagicMock, name: str) -> None:
    check("venues", name, await _replay(ledfx, SCENARIOS[name]))


async def test_venues_golden_in_safe_mode(ledfx: MagicMock) -> None:
    await _replay(ledfx, [NEW_STAGE, ADD_BIRD])
    enter_safe_mode(ledfx)
    check("venues", "safe_mode", await _replay(ledfx, SAFE_MODE))


@pytest.mark.skipif(updating(), reason="recording")
def test_every_golden_has_a_scenario() -> None:
    assert golden_names("venues") == {*SCENARIOS, "safe_mode"}
