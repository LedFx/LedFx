"""/api/v2/integrations/{integration_id}/osc: which OSC messages come, and what came of
them."""

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.actions import LightsOff
from ledfx.configuration.models import IntegrationEntry
from ledfx.integrations import IntegrationManager
from ledfx.integrations.osc_control import OSCControl
from ledfx.osc_messages import OscMessage
from tests.api_v2.virtuals_client import IDS, Client, core_of, expect_problem
from tests.test_utilities.buttons_and_faders import set_up
from tests.test_utilities.controlled_core import controlled_core

OSC = "int_0sc0000000"
LIVE = f"/api/v2/integrations/{OSC}/osc"
SPOTIFY = "int_mvs1c00000"


@pytest.fixture
def v2_ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    for core in controlled_core(monkeypatch, IDS):
        core.config.integrations += [
            IntegrationEntry(id=OSC, type="osc_control"),
            IntegrationEntry(id=SPOTIFY, type="spotify", config={"name": "Music"}),
        ]
        core.integrations = IntegrationManager(core)
        core.integrations.create_from_config(core.config.integrations)
        yield core


async def test_another_integration_has_none(v2_client: Client) -> None:
    for integration_id in (SPOTIFY, "int_gh0st00000"):
        resp = await v2_client.get(f"/api/v2/integrations/{integration_id}/osc")
        await expect_problem(resp, 404, "not-found")


async def test_what_it_hears(v2_client: Client) -> None:
    osc = core_of(v2_client).integrations.get_of_type(OSC, OSCControl)
    osc.take(OscMessage("/a", 0.5))
    osc.take(OscMessage("/go", None))
    osc.read_udp(b"no OSC")
    live = await (await v2_client.get(LIVE)).json()
    newest, older = live.pop("messages")
    assert live == {
        "udp": {"listens": False, "why_not": None},
        "tcp": {"listens": False, "why_not": None},
        "unreadable": 1,
        "left_out": 0,
        "tcp_without_frames": False,
    }
    assert (newest["message"], newest["value"]) == ("/go", None)
    assert older == {
        "message": "/a",
        "value": 0.5,
        "times": 1,
        "last_heard_at": older["last_heard_at"],
        "outcome": "not_set_up",
        "why": None,
        "mappings": [],
    }


async def test_what_each_mapping_did(v2_client: Client) -> None:
    core = core_of(v2_client)
    mapping = set_up(core, "/go", LightsOff(type="lights_off"))
    core.integrations.get_of_type(OSC, OSCControl).take(OscMessage("/go", 0.0))
    (message,) = (await (await v2_client.get(LIVE)).json())["messages"]
    assert message["mappings"] == [
        {"control_mapping_id": mapping.id, "outcome": "nothing", "why": None}
    ]
