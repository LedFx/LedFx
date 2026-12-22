"""GET /scenes answers from what it remembers, and shows every change at once."""

from collections.abc import AsyncIterator, Callable, Iterable, Iterator
from unittest.mock import MagicMock

import pytest

from ledfx.api.v2.core import encode
from ledfx.api.v2.core.turns import in_turns
from ledfx.api.v2.models import scenes as models
from ledfx.api.v2.routes import scenes as routes
from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.models import Scene, SceneVirtual, Segment
from ledfx.effect_builder.description import Description, read_description
from ledfx.scenes import SceneManager
from tests.api_v2.virtuals_client import IDS, Client
from tests.test_utilities.virtuals_core import cfg, running_core

PARTY = "scn_party00000"
BIRD = VirtualIdStr(IDS.bird)
MATRIX = VirtualIdStr(IDS.matrix)
MIRROR = VirtualIdStr(IDS.mirror)
EMPTY = VirtualIdStr(IDS.empty)


def _built(color: str, dial: str = "color") -> Description:
    return read_description(
        {
            "version": 1,
            "nodes": [{"id": "a", "type": "solid", "params": {"color": color}}],
            "output": "a",
            "dials": [{"id": dial, "node": "a", "param": "color"}],
        }
    )


class Party:
    """A scene with an entry for each thing that an answer can follow."""

    def __init__(self, core: MagicMock) -> None:
        self.core = core
        self.color = core.palette.colors.create("Mine", "#ff0000").id
        self.built = core.saved_effects.create("Built", _built("#00ff00")).id
        self.preset = core.presets.create("rainbow", "Fast", {"speed": 9.0})
        core.config.scenes[PARTY] = Scene(
            name="Party",
            virtuals={
                BIRD: SceneVirtual(
                    action="activate", type="rainbow", preset=self.preset
                ),
                MATRIX: SceneVirtual(
                    action="activate",
                    type="single_color",
                    config={"color": self.color},
                ),
                MIRROR: SceneVirtual(
                    action="activate", type="rainbow", config={"speed": 3.0}
                ),
                EMPTY: SceneVirtual(action="activate", type=self.built, config={}),
            },
        )
        core.scenes = SceneManager(core)

    @property
    def entries(self) -> dict[VirtualIdStr, SceneVirtual]:
        return self.core.config.scenes[PARTY].virtuals

    def settings_of(self, virtual_id: VirtualIdStr) -> dict[str, object]:
        config = self.entries[virtual_id].config
        assert config is not None
        return config

    def shown(self) -> dict[str, object]:
        scenes = self.core.scenes
        return models.Scene.of(
            PARTY, scenes.get_or_raise(PARTY), self.core, active=scenes.is_active(PARTY)
        ).model_dump()

    def worked_out_anew(self) -> dict[str, object]:
        self.core.scenes = SceneManager(self.core)
        self.core.presets._drawn.clear()
        return self.shown()


@pytest.fixture
def party(monkeypatch: pytest.MonkeyPatch) -> Iterator[Party]:
    for core in running_core(monkeypatch, IDS):
        yield Party(core)


@pytest.fixture
def v2_ledfx(party: Party) -> MagicMock:
    return party.core


CHANGES: dict[str, Callable[[Party], object]] = {
    "the preset it follows": lambda party: party.core.presets.update(
        "rainbow", party.preset, changes={"speed": 8.0}
    ),
    "that preset's settings, in place": lambda party: party.core.config.user_presets[
        "rainbow"
    ][party.preset].config.update(speed=7.0),
    "a new preset with its settings": lambda party: party.core.presets.create(
        "rainbow", "Same", {"speed": 3.0}
    ),
    "that preset is deleted": lambda party: party.core.presets.delete(
        "rainbow", party.preset
    ),
    "a saved colour": lambda party: party.core.palette.colors.update(
        party.color, value="#0000ff"
    ),
    "the default of a saved effect": lambda party: party.core.saved_effects.update(
        party.built, description=_built("#0000ff")
    ),
    "the settings of a saved effect": lambda party: party.core.saved_effects.update(
        party.built, description=_built("#00ff00", dial="tint")
    ),
    "an entry's settings, in place": lambda party: party.settings_of(MIRROR).update(
        speed=4.0
    ),
    "an entry's preset": lambda party: setattr(party.entries[BIRD], "preset", "reset"),
    "an entry's type": lambda party: party.entries.__setitem__(
        MIRROR,
        SceneVirtual(action="activate", type="single_color", config={"speed": 3.0}),
    ),
    "an entry's action": lambda party: setattr(party.entries[MIRROR], "action", "stop"),
    "an entry is gone": lambda party: party.entries.pop(MIRROR),
}


@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
def test_a_change_is_in_the_next_answer(
    party: Party, change: Callable[[Party], object]
) -> None:
    before = party.shown()
    assert party.shown() == before
    change(party)
    after = party.shown()
    assert after != before
    assert after == party.worked_out_anew()


def test_a_scene_is_active_by_the_colour_as_it_is_now(party: Party) -> None:
    party.core.config.scenes[PARTY].virtuals = {
        MATRIX: party.entries[MATRIX],
    }
    party.core.virtuals.set_effect(MATRIX, "single_color", cfg({"color": "red"}))
    assert party.core.scenes.is_active(PARTY)
    party.core.palette.colors.update(party.color, value="#0000ff")
    assert not party.core.scenes.is_active(PARTY)


def test_of_two_lights_on_the_same_pixels_the_later_one_is_on(party: Party) -> None:
    """Whichever of them is compared first."""
    core = party.core
    core.virtuals.set_segments(EMPTY, [Segment(IDS.strip, 0, 9, False)])
    core.config.scenes[PARTY].virtuals = {
        BIRD: SceneVirtual(action="activate", type="rainbow", config={"speed": 1.0}),
        EMPTY: SceneVirtual(action="activate", type="rainbow", config={"speed": 2.0}),
    }
    core.scenes.activate(PARTY)
    assert core.scenes.is_active(PARTY)
    core.virtuals.patch_effect(EMPTY, cfg({"speed": 3.0}))
    assert not core.scenes.is_active(PARTY)
    core.virtuals.patch_effect(EMPTY, cfg({"speed": 2.0}))
    assert core.scenes.is_active(PARTY)


def test_a_scene_that_is_right_where_it_differed_can_be_wrong_elsewhere(
    party: Party,
) -> None:
    """The light where it differed the last time is only the first compared."""
    core = party.core
    speed = {"speed": 1.0}
    core.config.scenes[PARTY].virtuals = {
        light: SceneVirtual(action="activate", type="rainbow", config=dict(speed))
        for light in (BIRD, MATRIX)
    }
    core.virtuals.set_effect(BIRD, "rainbow", cfg({"speed": 2.0}))
    core.virtuals.set_effect(MATRIX, "rainbow", cfg(speed))
    assert not core.scenes.is_active(PARTY)  # for dj bird
    core.virtuals.patch_effect(BIRD, cfg(speed))
    core.virtuals.patch_effect(MATRIX, cfg({"speed": 2.0}))
    assert not core.scenes.is_active(PARTY)


async def test_a_scene_deleted_while_the_list_is_worked_out(
    party: Party, monkeypatch: pytest.MonkeyPatch
) -> None:
    scenes = party.core.config.scenes
    scenes["scn_calm000000"] = scenes[PARTY].model_copy(update={"name": "Calm"})

    async def with_a_delete(ids: Iterable[str]) -> AsyncIterator[str]:
        for scene_id in ids:
            scenes.pop("scn_calm000000", None)
            yield scene_id

    monkeypatch.setattr(routes, "in_turns", with_a_delete)
    assert [scene.id for scene in await routes.list_scenes(party.core)] == [PARTY]


async def test_the_list_is_worked_out_and_encoded_in_turns(
    v2_client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    in_turns_at: list[str] = []

    def noting(place: str) -> Callable[[Iterable[object]], AsyncIterator[object]]:
        def noted(items: Iterable[object]) -> AsyncIterator[object]:
            in_turns_at.append(place)
            return in_turns(items)

        return noted

    monkeypatch.setattr(routes, "in_turns", noting("worked out"))
    monkeypatch.setattr(encode, "in_turns", noting("encoded"))
    response = await v2_client.get("/api/v2/scenes")
    assert [scene["id"] for scene in await response.json()] == [PARTY]
    assert in_turns_at == ["worked out", "encoded"]


def test_nothing_is_worked_out_twice(
    party: Party, monkeypatch: pytest.MonkeyPatch
) -> None:
    party.shown()
    work = MagicMock(side_effect=AssertionError("it is remembered"))
    monkeypatch.setattr(party.core.scenes, "settings_started_by", work)
    monkeypatch.setattr(party.core.presets, "presets_of", work)
    monkeypatch.setattr(models, "effect_state", work)
    party.shown()


def test_a_deleted_scene_is_forgotten(party: Party) -> None:
    party.shown()
    del party.core.config.scenes[PARTY]
    party.core.scenes.active_ids()
    assert party.core.scenes._started == {}
    assert party.core.scenes._differs_in == {}
