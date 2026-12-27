"""Which lights are only there for a Blender (VirtualManager.blender_helpers)."""

import copy
import json
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import Segment, replace_model
from ledfx.configuration.store import ConfigStore
from ledfx.derived_changes import LOOK_EVERY_S, DerivedChanges
from ledfx.events import Event, Events, Resource, ResourceChangedEvent
from tests.test_utilities.device_core import core_on_a_fake_network
from tests.test_utilities.fake_loop import FakeLoop
from tests.test_utilities.virtuals_core import (
    add_virtual,
    another_light,
    cfg,
    running_core,
)

RELEASE_2_2_1 = Path(__file__).parent / "configs" / "release_2_2_1.json"
# As the page of LedFx 2 has them, from 2.1.0 on.
ICONS = {
    "mask": "mdi:guy-fawkes-mask",
    "foreground": "mdi:star",
    "background": "mdi:wallpaper",
}
MASK = ICONS["mask"]
HELPER = VirtualId("helper")
MATRIX = VirtualId("matrix")
ON_DUMMY: list[list[object]] = [["strip", 0, 9, False]]


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """The device "strip" is a dummy, and "matrix" has LEDs."""
    for core in running_core(monkeypatch):
        core.devices.get("strip").type = "dummy"
        yield core


def add_light(
    ledfx: MagicMock, name: str, icon: str, segments: list[list[object]]
) -> None:
    virtual = add_virtual(ledfx, HELPER, name, segments)
    config = replace_model(virtual.config, icon_name=icon)
    ledfx.virtuals.set_config(HELPER, config)


@pytest.mark.parametrize(("role", "icon"), ICONS.items())
def test_a_helper_of_ledfx_2s_page_needs_no_blender(
    ledfx: MagicMock, role: str, icon: str
) -> None:
    add_light(ledfx, f"TV-{role}", icon, ON_DUMMY)
    assert ledfx.virtuals.blender_helpers() == {HELPER}


@pytest.mark.parametrize(
    ("name", "icon", "segments"),
    [
        pytest.param("TV-mask", MASK, [["matrix", 0, 9, False]], id="LEDs"),
        pytest.param("TV-mask", "mdi:led-strip", ON_DUMMY, id="another icon"),
        pytest.param("TV-mask", ICONS["foreground"], ON_DUMMY, id="another role"),
        pytest.param("TV", MASK, ON_DUMMY, id="another name"),
        pytest.param("mask", MASK, ON_DUMMY, id="only the role as its name"),
        pytest.param("TV-mask", MASK, [], id="no segments"),
        pytest.param("TV-mask", MASK, [["gap", 0, 9, False]], id="only a gap"),
        pytest.param("TV-mask", MASK, [["gone", 0, 9, False]], id="a missing device"),
        pytest.param(
            "TV-mask", MASK, [*ON_DUMMY, ["matrix", 0, 9, False]], id="some LEDs"
        ),
    ],
)
def test_somebodys_own_light_is_no_helper(
    ledfx: MagicMock, name: str, icon: str, segments: list[list[object]]
) -> None:
    add_light(ledfx, name, icon, segments)
    assert ledfx.virtuals.blender_helpers() == set()


def test_a_light_on_two_dummy_devices_is_no_helper(ledfx: MagicMock) -> None:
    ledfx.devices.get("matrix").type = "dummy"
    add_light(ledfx, "TV-mask", MASK, [*ON_DUMMY, ["matrix", 0, 9, False]])
    assert ledfx.virtuals.blender_helpers() == set()


def test_each_change_that_makes_or_ends_a_helper_is_said(ledfx: MagicMock) -> None:
    ledfx.loop = loop = FakeLoop()
    ledfx.events = Events(ledfx)
    add_light(ledfx, "TV-mask", "mdi:led-strip", ON_DUMMY)
    loop.run_ready()
    changes = DerivedChanges(ledfx)
    changes.watch([Resource.VIRTUAL])
    said: list[str | None] = []

    def listen(event: ResourceChangedEvent) -> None:
        # What the change itself says of its light comes before the look.
        if event.resource is Resource.VIRTUAL:
            said.append(event.id)

    ledfx.events.add_listener(listen, Event.RESOURCE_CHANGED)
    virtuals = ledfx.virtuals

    def helper_and_told() -> tuple[bool, bool]:
        loop.run_ready()
        said.clear()
        loop.advance(LOOK_EVERY_S)
        loop.run_ready()
        return HELPER in virtuals.blender_helpers(), said == [HELPER]

    def set_icon(icon: str) -> None:
        config = replace_model(virtuals.get(HELPER).config, icon_name=icon)
        virtuals.set_config(HELPER, config)

    assert helper_and_told() == (False, False)
    set_icon(MASK)
    assert helper_and_told() == (True, True)
    virtuals.rename(HELPER, "Mine")
    assert helper_and_told() == (False, True)
    virtuals.set_effect(
        MATRIX, "blender", cfg({}), parts={"mask": another_light(HELPER)}
    )
    assert helper_and_told() == (True, True)
    virtuals.set_segments(HELPER, [Segment("matrix", 0, 9, False)])
    assert helper_and_told() == (False, True)
    virtuals.set_segments(HELPER, [Segment("strip", 0, 9, False)])
    assert helper_and_told() == (True, True)
    virtuals.patch_part(MATRIX, "mask", cfg({"virtual_id": ""}))
    assert helper_and_told() == (False, True)
    virtuals.patch_part(MATRIX, "mask", cfg({"virtual_id": HELPER}))
    assert helper_and_told() == (True, True)
    virtuals.remove(MATRIX)
    assert helper_and_told() == (False, True)


def _with_helpers_of_wall(config: dict[str, list[dict[str, object]]]) -> None:
    """What the page of 2.2.1 adds for a Blender on "Wall": it calls the helpers by
    that light's id, and LedFx gives the light of each the icon of its device."""
    for role, icon in ICONS.items():
        name = f"wall-{role}"
        for section in ("devices", "virtuals"):
            [entry] = [e for e in config[section] if e["id"] == "desk-strip"]
            text = json.dumps(entry).replace("desk-strip", name)
            helper = json.loads(text)
            helper["config"] |= {"name": name, "icon_name": icon}
            config[section].append(helper)


async def test_the_helpers_in_a_config_of_2_2_1_while_no_light_has_an_effect(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config = json.loads(RELEASE_2_2_1.read_text("utf-8"))
    _with_helpers_of_wall(config)
    for virtual in config["virtuals"]:
        virtual.pop("effect", None)
    (tmp_path / "config.json").write_text(json.dumps(config), "utf-8")
    store = ConfigStore.load(str(tmp_path))
    assert store.quarantined == 0
    settings = copy.deepcopy(store.data.model_dump(mode="json"))
    async with core_on_a_fake_network(monkeypatch, settings) as core:
        helpers = core.virtuals.blender_helpers()
        names = {core.virtuals.get(helper).name for helper in helpers}
        assert names == {"wall-mask", "wall-foreground", "wall-background"}
        # Its placeholders for gaps are gone, so no page has to hide one.
        assert not [v for v in core.virtuals.values() if v.name.startswith("gap-")]
