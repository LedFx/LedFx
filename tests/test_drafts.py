"""Effects that are being made: from their first definition to the saved effect."""

import asyncio
import json
import threading
import time
import timeit
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
from PIL import Image

from ledfx import drafts
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.models import EffectPart, replace_model
from ledfx.drafts import (
    MAX_DRAFTS,
    Draft,
    DraftChanges,
    DraftSound,
    EffectOnLight,
    LightLost,
)
from ledfx.effect_builder.description import Description, read_description
from ledfx.effect_builder.drawing import PictureDrawer
from ledfx.effect_builder.effect import BuiltEffect, grid_of
from ledfx.effect_builder.follow import Signals
from ledfx.effect_builder.frame import Grid, Moment
from ledfx.effect_builder.frame import Image as NodeImage
from ledfx.effect_builder.node_types import Params
from ledfx.effect_builder.pace import Pace, PaceKeeper
from ledfx.effect_builder.program import NodeFailed, Program
from ledfx.effect_builder.saved_type import SavedEffect
from ledfx.effect_builder.screen import Screen, Shape, shape_of
from ledfx.effect_builder.version import TooHeavy, Version, version_of
from ledfx.effects import DummyEffect
from ledfx.effects.temporal import TemporalEffect
from ledfx.errors import Conflict, Invalid, NotFound, SafeMode
from ledfx.events import Events, Resource, ResourceChangedEvent, is_automated
from ledfx.preview import PreviewFrame, PreviewKind, PreviewSampler, PreviewStream
from ledfx.saved_effects import Holder
from ledfx.virtuals import Virtual
from tests.test_utilities.clock import HandClock
from tests.test_utilities.sentences import key_of, refused_with
from tests.test_utilities.virtuals_core import (
    add_virtual,
    cfg,
    enter_safe_mode,
    running_core,
)

BIRD = VirtualId("dj bird")
EMPTY = VirtualId("empty")
MATRIX = VirtualId("matrix")
RED = [255.0, 0.0, 0.0]
BLACK = [0.0, 0.0, 0.0]
GREEN = [0.0, 255.0, 0.0]
BLUE = [0.0, 0.0, 255.0]
STRIP = Shape(pixel_count=10, rows=1)
# running_core stops the drawing thread from calling it: here a test asks for each
# frame.
draw_frame = Virtual.draw_frame
TOO_SLOW_AT_THIS_SIZE = "effect_too_slow_at_size"


@pytest.fixture
async def core(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MagicMock]:
    for ledfx in running_core(monkeypatch):
        ledfx.loop = asyncio.get_running_loop()
        ledfx.preview_sampler = PreviewSampler(ledfx)
        for virtual in ledfx.virtuals.values():
            cuts = replace_model(virtual.config, transition_time=0)
            virtual.replace_config(cuts)
        yield ledfx
        for draft in ledfx.drafts.all():
            ledfx.drafts.end(draft.id)
        ledfx.preview_sampler.close()


def _node(type_id: str, **params: object) -> Description:
    return read_description(
        {
            "version": 1,
            "nodes": [{"id": "a", "type": type_id, "params": params}],
            "output": "a",
        }
    )


def _solid(color: str) -> Description:
    return _node("solid", color=color)


async def _start(
    core: MagicMock,
    color: str = "#ff0000",
    virtual_id: VirtualId | None = BIRD,
    effect_id: str | None = None,
) -> Draft:
    return await core.drafts.create(
        _solid(color), duration_s=60, virtual_id=virtual_id, effect_id=effect_id
    )


def _light(core: MagicMock, virtual_id: VirtualId = BIRD) -> Virtual:
    return core.virtuals.get_or_raise(virtual_id)


def _next_color(virtual: Virtual) -> list[float]:
    """Of the first pixel, in the next frame that the light sends."""
    virtual.assembled_frame = None
    draw_frame(virtual)
    assert virtual.assembled_frame is not None, "no frame"
    return virtual.assembled_frame[0].tolist()


def _notices(core: MagicMock, draft: Draft) -> list[str]:
    """What was told about the draft since the last call."""
    events = [call.args[0] for call in core.events.fire_event.call_args_list]
    core.events.fire_event.reset_mock()
    return [
        event.change
        for event in events
        if isinstance(event, ResourceChangedEvent)
        and (event.resource, event.id) == (Resource.EFFECT_DRAFT, draft.id)
    ]


PassTime = Callable[[float], Awaitable[None]]


@pytest.fixture
async def pass_time(monkeypatch: pytest.MonkeyPatch) -> PassTime:
    """Moves the clock of the loop on by some seconds, which rings the timers that are
    due by then. So a slow computer can't be late for a draft that lives for 60."""
    loop = asyncio.get_running_loop()
    real_time, passed = loop.time, 0.0
    monkeypatch.setattr(loop, "time", lambda: real_time() + passed)

    async def passes(seconds: float) -> None:
        nonlocal passed
        passed += seconds
        await asyncio.sleep(0.001)  # the timers that were due before this ring first

    return passes


def _refuse(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    """Every try-out from now on ends in error."""
    refusal = MagicMock(side_effect=error)
    monkeypatch.setattr(drafts, "try_out", refusal)
    monkeypatch.setattr(BuiltEffect, "try_out", refusal)


@pytest.fixture
def checking_takes_long(monkeypatch: pytest.MonkeyPatch) -> threading.Event:
    """Every try-out from now on waits until this is set."""
    go_on = threading.Event()

    def try_out(*_arguments: object) -> Pace:
        assert go_on.wait(5)
        return Pace.FULL

    monkeypatch.setattr(drafts, "try_out", try_out)
    monkeypatch.setattr(BuiltEffect, "try_out", try_out)
    return go_on


def _effect_of(virtual: Virtual) -> SavedEffect:
    effect = virtual.active_effect
    assert isinstance(effect, SavedEffect)
    return effect


def _break(monkeypatch: pytest.MonkeyPatch, version: Version) -> None:
    """It passes the check and the try-out, and fails while it is shown."""
    monkeypatch.setattr(version, "on", MagicMock(side_effect=ValueError("broken")))


# ---- on a light ----------------------------------------------------------------


async def test_a_change_shows_from_the_next_frame_on(core: MagicMock) -> None:
    draft = await _start(core)
    assert _next_color(_light(core)) == RED
    assert _notices(core, draft) == ["changed"]
    assert await core.drafts.change(draft.id, description=_solid("#0000ff")) is draft
    assert _next_color(_light(core)) == BLUE
    assert (draft.revision, draft.effect.status.revision) == (2, 2)
    await _looked_at()
    assert _notices(core, draft) == ["changed"]
    core.drafts.end(draft.id)
    assert _light(core).draft is None
    assert _notices(core, draft) == ["removed"]
    with pytest.raises(NotFound):
        core.drafts.end(draft.id)


async def test_a_change_takes_the_lights_back_that_the_silence_let_go(
    core: MagicMock,
) -> None:
    draft = await _start(core)
    core.silence_scene = MagicMock()
    ask = core.silence_scene.someone_asks_for_light
    await core.drafts.change(draft.id)  # a client only renews it
    ask.assert_not_called()
    await core.drafts.change(draft.id, description=_solid("#0000ff"))
    ask.assert_called_once_with()


# ---- its pictures ---------------------------------------------------------------


@pytest.fixture
def assets(core: MagicMock, tmp_path: Path) -> Path:
    core.config_dir = str(tmp_path)
    folder = tmp_path / "assets"
    folder.mkdir()
    return folder


def _paint(path: Path, color: str, size: int = 4) -> None:
    Image.new("RGB", (size, size), color).save(path)


@pytest.fixture
def drawn_with(monkeypatch: pytest.MonkeyPatch) -> list[set[str]]:
    """The pictures that were there at each drawing of a picture."""
    drawn: list[set[str]] = []
    draw = PictureDrawer.draw

    def noted(
        self: PictureDrawer,
        params: Params,
        moment: Moment,
        images: Mapping[str, NodeImage],
    ) -> NodeImage:
        drawn.append({src for src, found in moment.pictures.items() if found})
        return draw(self, params, moment, images)

    monkeypatch.setattr(PictureDrawer, "draw", noted)
    return drawn


async def test_a_draft_has_its_picture_from_the_first_frame_on(
    core: MagicMock, assets: Path, drawn_with: list[set[str]]
) -> None:
    """It is there for the try-out too, which measures nothing without it."""
    _paint(assets / "a.png", "#ff0000")
    _paint(assets / "b.png", "#0000ff")
    draft = await core.drafts.create(
        _node("picture", image="a.png"), duration_s=60, virtual_id=BIRD
    )
    assert drawn_with[0] == {"a.png"}
    assert _next_color(_light(core)) == RED
    drawn_with.clear()
    await core.drafts.change(draft.id, description=_node("picture", image="b.png"))
    assert "b.png" in drawn_with[0]
    assert _next_color(_light(core)) == BLUE


async def test_a_picture_that_was_uploaded_shows_when_the_draft_is_sent_again(
    core: MagicMock, assets: Path
) -> None:
    description = _node("picture", image="a.png")
    draft = await core.drafts.create(description, duration_s=60, virtual_id=BIRD)
    assert _next_color(_light(core)) == BLACK
    _paint(assets / "a.png", "#ff0000")
    await core.drafts.change(draft.id, description=description)
    assert _next_color(_light(core)) == RED
    # Another one in its place.
    _paint(assets / "a.png", "#0000ff", size=5)
    await core.drafts.change(draft.id, description=description)
    assert _next_color(_light(core)) == BLUE


async def test_the_saved_effect_goes_on_with_the_pictures(
    core: MagicMock, assets: Path
) -> None:
    _paint(assets / "a.png", "#ff0000")
    draft = await core.drafts.create(
        _node("picture", image="a.png"), duration_s=60, virtual_id=BIRD
    )
    assert _next_color(_light(core)) == RED
    core.drafts.save(draft.id, name="Logo")
    assert _next_color(_light(core)) == RED


@pytest.mark.parametrize("change", ["move", "save"])
async def test_a_picture_that_was_uploaded_shows_after_a_move_and_a_save(
    core: MagicMock, assets: Path, change: str
) -> None:
    draft = await core.drafts.create(
        _node("picture", image="a.png"), duration_s=60, virtual_id=BIRD
    )
    assert _next_color(_light(core)) == BLACK
    _paint(assets / "a.png", "#ff0000")
    light = _light(core, MATRIX if change == "move" else BIRD)
    if change == "move":
        await core.drafts.change(draft.id, virtual_id=MATRIX)
    else:
        core.drafts.save(draft.id, name="Logo")
    async with asyncio.timeout(5):
        while _next_color(light) != RED:
            await asyncio.sleep(0.001)


async def test_a_picture_that_was_deleted_stays_wherever_the_draft_goes(
    core: MagicMock, assets: Path
) -> None:
    """Also on the light where it stays, when another refuses it."""
    _paint(assets / "a.png", "#ff0000")
    draft = await core.drafts.create(
        _node("picture", image="a.png"), duration_s=60, virtual_id=BIRD
    )
    (assets / "a.png").unlink()
    with pytest.raises(Conflict):
        await core.drafts.change(draft.id, virtual_id=EMPTY)
    assert _next_color(_light(core)) == RED
    await core.drafts.change(draft.id, virtual_id=MATRIX)
    assert _next_color(_light(core, MATRIX)) == RED


@pytest.mark.parametrize("change", ["move", "definition"])
async def test_a_refused_change_brings_no_picture(
    core: MagicMock, assets: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """The draft lacks one that was uploaded since."""
    description = _node("picture", image="a.png")
    draft = await core.drafts.create(description, duration_s=60, virtual_id=BIRD)
    assert _next_color(_light(core)) == BLACK
    _paint(assets / "a.png", "#ff0000")
    too_slow = MagicMock(side_effect=TooHeavy("a"))
    monkeypatch.setattr(drafts, "try_out", too_slow)
    monkeypatch.setattr("ledfx.effect_builder.effect.try_out", too_slow)
    with pytest.raises((Conflict, Invalid)):
        if change == "move":
            await core.drafts.change(draft.id, virtual_id=MATRIX)
        else:
            await core.drafts.change(draft.id, description=description)
    too_slow.assert_called_once()
    assert _next_color(_light(core)) == BLACK


@pytest.fixture
def reading_for_a_move(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> asyncio.Event:
    """Pictures that a draft has already are read only when this is set."""
    go_on = asyncio.Event()
    load = core.pictures.load
    seen: set[str] = set()

    async def slowly(srcs: set[str]) -> object:
        if srcs <= seen:
            await go_on.wait()
        seen.update(srcs)
        return await load(srcs)

    monkeypatch.setattr(core.pictures, "load", slowly)
    return go_on


async def test_a_definition_that_comes_while_a_draft_moves_is_tried_with_its_picture(
    core: MagicMock,
    assets: Path,
    drawn_with: list[set[str]],
    reading_for_a_move: asyncio.Event,
) -> None:
    _paint(assets / "a.png", "#ff0000")
    _paint(assets / "b.png", "#0000ff")
    draft = await core.drafts.create(_node("picture", image="a.png"), duration_s=60)
    move = asyncio.create_task(core.drafts.change(draft.id, virtual_id=BIRD))
    await asyncio.sleep(0)
    await core.drafts.change(draft.id, description=_node("picture", image="b.png"))
    drawn_with.clear()
    reading_for_a_move.set()
    await move
    assert "b.png" in drawn_with[0]
    assert _next_color(_light(core)) == BLUE


async def test_a_draft_can_end_while_its_pictures_are_read_for_a_move(
    core: MagicMock, assets: Path, reading_for_a_move: asyncio.Event
) -> None:
    _paint(assets / "a.png", "#ff0000")
    draft = await core.drafts.create(_node("picture", image="a.png"), duration_s=60)
    move = asyncio.create_task(core.drafts.change(draft.id, virtual_id=BIRD))
    await asyncio.sleep(0)
    core.drafts.end(draft.id)
    reading_for_a_move.set()
    with pytest.raises(NotFound):
        await move
    assert core.drafts.on_light(BIRD) is None


async def test_a_draft_takes_its_pictures_to_another_light(
    core: MagicMock, assets: Path, drawn_with: list[set[str]]
) -> None:
    _paint(assets / "a.png", "#ff0000", size=64)
    draft = await core.drafts.create(
        _node("picture", image="a.png", fit="stretch"), duration_s=60
    )
    await core.drafts.change(draft.id, virtual_id=BIRD)
    assert drawn_with[0] == {"a.png"}
    assert _next_color(_light(core)) == RED


_BY_BASS = _node(
    "solid",
    color="#ff0000",
    brightness={"follow": "bass", "from": 0, "to": 1, "rise_ms": 0, "fall_ms": 0},
)


@pytest.fixture
def loud_test_sound(monkeypatch: pytest.MonkeyPatch) -> None:
    loud = Signals({"bass": 1.0}, {}, np.zeros(0, np.float32))
    monkeypatch.setattr(drafts, "made_up_sound", MagicMock(return_value=loud))


@pytest.mark.usefixtures("loud_test_sound")
async def test_a_draft_can_hear_a_made_up_sound(core: MagicMock) -> None:
    draft = await core.drafts.create(
        _BY_BASS, duration_s=60, virtual_id=BIRD, sound=DraftSound.TEST
    )
    assert _next_color(_light(core)) == RED
    await core.drafts.change(draft.id, sound=DraftSound.LIVE)
    assert _next_color(_light(core)) == BLACK  # no music plays


async def test_another_sound_is_no_new_revision(core: MagicMock) -> None:
    draft = await _start(core)
    assert draft.effect.sound is DraftSound.LIVE
    draft.effect._memory.seconds = 12.0
    _notices(core, draft)
    await core.drafts.change(draft.id, sound=DraftSound.TEST)
    assert draft.effect.sound is DraftSound.TEST
    assert draft.revision == 1
    assert draft.effect._memory.seconds == 12.0
    assert _notices(core, draft) == ["changed"]
    await core.drafts.change(draft.id, sound=DraftSound.TEST)
    await core.drafts.change(draft.id)
    assert _notices(core, draft) == []


async def test_a_new_definition_keeps_the_sound(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = await _start(core)
    await core.drafts.change(draft.id, sound=DraftSound.TEST)
    await core.drafts.change(draft.id, description=_solid("#0000ff"))
    assert draft.effect.sound is DraftSound.TEST
    _refuse(monkeypatch, TooHeavy("a"))
    with pytest.raises(Invalid):
        await core.drafts.change(
            draft.id, description=_solid("#00ff00"), sound=DraftSound.LIVE
        )
    assert draft.effect.sound is DraftSound.TEST


@pytest.mark.usefixtures("loud_test_sound")
async def test_only_the_draft_hears_the_made_up_sound(core: MagicMock) -> None:
    saved = core.saved_effects.create("By bass", _BY_BASS)
    core.virtuals.set_effect(MATRIX, saved.id, cfg({}))
    draft = await core.drafts.create(
        _BY_BASS, duration_s=60, virtual_id=BIRD, sound=DraftSound.TEST
    )
    assert _next_color(_light(core)) == RED
    assert _next_color(_light(core, MATRIX)) == BLACK
    core.drafts.save(draft.id, name="Mine")
    assert _effect_of(_light(core))._present_signals().levels == {}


async def test_the_time_goes_on_through_a_change(core: MagicMock) -> None:
    draft = await core.drafts.create(_node("waves"), duration_s=60, virtual_id=BIRD)
    draft.effect._memory.seconds = 12.0
    await core.drafts.change(draft.id, description=_node("waves", speed=0.5))
    _next_color(_light(core))
    assert draft.effect._memory.seconds >= 12.0


@pytest.mark.parametrize(
    ("error", "key"),
    [(NodeFailed("a"), "node_not_drawn"), (TooHeavy("a"), "effect_too_slow")],
)
async def test_what_the_light_can_not_draw_is_refused(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch, error: Exception, key: str
) -> None:
    draft = await _start(core)
    _refuse(monkeypatch, error)
    for sent in (
        core.drafts.change(draft.id, description=_solid("#0000ff")),
        _start(core, "#0000ff", MATRIX),
    ):
        with pytest.raises(Invalid) as refused:
            await sent
        assert refused.value.loc == ("body", "definition", "nodes", 0)
        assert refused.value.message is not None
        assert refused.value.message.key == key
    assert _next_color(_light(core)) == RED
    assert draft.revision == 1
    assert core.drafts.all() == [draft]
    assert not _light(core, MATRIX).runs


async def test_a_change_that_is_refused_changes_nothing(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = await _start(core)
    end = draft.end_timer
    _refuse(monkeypatch, TooHeavy("a"))
    with pytest.raises(Invalid):
        await core.drafts.change(
            draft.id,
            description=_solid("#0000ff"),
            duration_s=5,
            name="Blue",
            sound=DraftSound.TEST,
        )
    with pytest.raises(Conflict):
        await core.drafts.change(draft.id, virtual_id=MATRIX)
    assert (draft.duration_s, draft.name) == (60, None)
    assert draft.virtual_id == BIRD
    assert end is not None and draft.end_timer is end and not end.cancelled()
    assert draft.effect.sound is DraftSound.LIVE


async def test_what_a_later_change_set_stays(
    core: MagicMock, checking_takes_long: threading.Event
) -> None:
    """Also when the definition of the earlier one takes longer to check."""
    draft = await _start(core, virtual_id=None)
    core.virtuals.show_draft(BIRD, draft.effect, MagicMock())
    draft.virtual_id = BIRD
    blue = _solid("#0000ff")
    earlier = asyncio.create_task(
        core.drafts.change(
            draft.id,
            description=blue,
            duration_s=5,
            name="Earlier",
            sound=DraftSound.TEST,
        )
    )
    await asyncio.sleep(0)
    await core.drafts.change(
        draft.id, duration_s=70, name="Later", sound=DraftSound.LIVE
    )
    checking_takes_long.set()
    await earlier
    assert draft.description is blue
    assert (draft.duration_s, draft.name) == (70, "Later")
    assert draft.effect.sound is DraftSound.LIVE


async def test_a_new_name_is_told_of_the_draft_and_of_its_light(
    core: MagicMock,
) -> None:
    draft = await _start(core)
    for name, told in (("Wave", True), ("Wave", False)):
        core.events.fire_event.reset_mock()
        await core.drafts.change(draft.id, name=name)
        fired = [call.args[0] for call in core.events.fire_event.call_args_list]
        resources = [
            (event.resource, event.id)
            for event in fired
            if isinstance(event, ResourceChangedEvent)
        ]
        both = [(Resource.VIRTUAL, BIRD), (Resource.EFFECT_DRAFT, draft.id)]
        assert resources == (both if told else [])


async def test_a_new_duration_is_told(core: MagicMock) -> None:
    draft = await _start(core)
    _notices(core, draft)
    await core.drafts.change(draft.id, duration_s=90)
    assert _notices(core, draft) == ["changed"]
    await core.drafts.change(draft.id, duration_s=90)
    assert _notices(core, draft) == []


async def test_the_later_of_two_definitions_stays(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also when the earlier one takes longer to check."""
    draft = await _start(core)
    go_on = threading.Event()

    def try_out(_effect: BuiltEffect, version: Version, _pictures: object) -> Pace:
        if version.description is green:
            assert go_on.wait(5)
        return Pace.FULL

    monkeypatch.setattr(BuiltEffect, "try_out", try_out)
    green, blue = _solid("#00ff00"), _solid("#0000ff")
    earlier = asyncio.create_task(core.drafts.change(draft.id, description=green))
    await asyncio.sleep(0)
    await core.drafts.change(draft.id, description=blue)
    go_on.set()
    await earlier
    assert draft.description is blue
    assert draft.revision == 2
    assert _next_color(_light(core)) == BLUE


async def test_a_draft_can_end_while_its_definition_is_checked(
    core: MagicMock, checking_takes_long: threading.Event
) -> None:
    draft = await _start(core, virtual_id=None)
    core.virtuals.show_draft(BIRD, draft.effect, MagicMock())
    draft.virtual_id = BIRD
    change = asyncio.create_task(
        core.drafts.change(draft.id, description=_solid("#0000ff"))
    )
    await asyncio.sleep(0)
    core.drafts.end(draft.id)
    checking_takes_long.set()
    with pytest.raises(NotFound):
        await change


async def test_a_light_can_be_deleted_while_a_draft_is_checked(
    core: MagicMock, checking_takes_long: threading.Event
) -> None:
    starting = asyncio.create_task(_start(core))
    await asyncio.sleep(0)
    core.virtuals.remove(BIRD)
    checking_takes_long.set()
    with pytest.raises(NotFound):
        await starting
    assert core.drafts.all() == []


async def test_a_light_can_lose_its_pixels_while_a_draft_moves_there(
    core: MagicMock, checking_takes_long: threading.Event
) -> None:
    draft = await _start(core, virtual_id=None)
    core.virtuals.show_draft(MATRIX, draft.effect, MagicMock())
    draft.virtual_id = MATRIX
    moving = asyncio.create_task(core.drafts.change(draft.id, virtual_id=BIRD))
    await asyncio.sleep(0)
    core.virtuals.set_segments(BIRD, [])
    checking_takes_long.set()
    with pytest.raises(Conflict):
        await moving
    assert draft.virtual_id == MATRIX
    assert _light(core, MATRIX).draft is draft.effect


async def test_a_draft_can_lose_its_light_while_it_is_changed(core: MagicMock) -> None:
    """The try-out finds no light to measure on."""
    draft = await _start(core)
    draft.effect._deactivate()
    await core.drafts.change(draft.id, description=_solid("#0000ff"))
    assert draft.revision == 2


async def test_its_end_is_not_a_person_who_operates_the_light(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A silence scene that shows would end otherwise."""
    core.events.automated = Events(core).automated
    draft = await _start(core)
    automated: list[bool] = []
    take_off = Virtual.take_draft_off

    def take_draft_off(virtual: Virtual) -> None:
        automated.append(is_automated())
        take_off(virtual)

    monkeypatch.setattr(Virtual, "take_draft_off", take_draft_off)
    core.drafts.end(draft.id)
    assert automated == [True]


async def test_it_is_told_why_it_lost_its_light(core: MagicMock) -> None:
    draft = await _start(core)
    _notices(core, draft)
    core.virtuals.set_active(BIRD, False)
    assert (draft.virtual_id, draft.light_lost) == (None, LightLost.OFF)
    assert _notices(core, draft) == ["changed"]
    assert core.drafts.on_light(BIRD) is None
    # It goes on, and can be shown again.
    await core.drafts.change(draft.id, description=_solid("#0000ff"))
    await core.drafts.change(draft.id, virtual_id=BIRD)
    assert _next_color(_light(core)) == BLUE
    assert (draft.virtual_id, draft.light_lost) == (BIRD, None)
    assert core.drafts.on_light(BIRD) is draft


async def test_a_light_that_is_switched_off_stays_dark(core: MagicMock) -> None:
    core.virtuals.set_effect(BIRD, _saved(core, "#00ff00"), cfg({}))
    core.virtuals.set_active(BIRD, False)
    draft = await _start(core)
    assert (draft.virtual_id, draft.light_lost) == (None, LightLost.OFF)
    assert not _light(core).runs
    await core.drafts.change(draft.id, virtual_id=BIRD)
    assert draft.light_lost is LightLost.OFF

    core.virtuals.set_active(BIRD, True)
    assert _next_color(_light(core)) == GREEN
    await core.drafts.change(draft.id, virtual_id=BIRD)
    assert (draft.virtual_id, draft.light_lost) == (BIRD, None)
    assert _next_color(_light(core)) == RED


async def test_while_ledfx_is_paused_the_draft_waits(core: MagicMock) -> None:
    core.virtuals.set_paused(True)
    draft = await _start(core)
    assert (draft.virtual_id, draft.light_lost) == (BIRD, None)
    device = core.devices.get("strip")
    draw_frame(_light(core))
    assert device.frames == 0
    core.virtuals.set_paused(False)
    assert _next_color(_light(core)) == RED
    assert device.frames == 1


@pytest.mark.parametrize("runs_out", [False, True])
async def test_the_light_goes_back_to_exactly_what_it_ran(
    core: MagicMock, pass_time: PassTime, runs_out: bool
) -> None:
    core.virtuals.set_effect(BIRD, _saved(core, "#00ff00"), cfg({"brightness": 0.5}))
    effect = _effect_of(_light(core))
    effect._memory.seconds = 12.0
    draft = await _start(core)
    _next_color(_light(core))
    if runs_out:
        await pass_time(61)
    else:
        core.drafts.end(draft.id)
    assert _light(core).active_effect is effect
    assert _light(core).active
    assert _next_color(_light(core)) == [0.0, 127.5, 0.0]
    assert 12.0 <= effect._memory.seconds < 12.5


async def test_what_was_changed_under_the_draft_stays(core: MagicMock) -> None:
    core.virtuals.set_effect(BIRD, _saved(core, "#00ff00"), cfg({}))
    draft = await _start(core)
    core.virtuals.patch_effect(BIRD, cfg({"brightness": 0.5}))
    assert draft.light_lost is LightLost.EFFECT
    core.drafts.end(draft.id)
    assert _next_color(_light(core)) == [0.0, 127.5, 0.0]


async def test_another_draft_on_its_light(core: MagicMock) -> None:
    first = await _start(core)
    second = await _start(core, "#0000ff")
    assert first.light_lost is LightLost.OTHER_DRAFT
    core.drafts.end(first.id)
    assert _next_color(_light(core)) == BLUE
    assert core.drafts.on_light(BIRD) is second


async def test_a_draft_moves_to_another_light(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = await _start(core)
    starts_again = MagicMock()
    monkeypatch.setattr(draft.effect, "show_revision", starts_again)
    await core.drafts.change(draft.id, virtual_id=MATRIX)
    starts_again.assert_not_called()
    assert not _light(core).runs
    assert _next_color(_light(core, MATRIX)) == RED
    with pytest.raises(Conflict):
        await core.drafts.change(draft.id, virtual_id=EMPTY)
    _refuse(monkeypatch, TooHeavy("a"))
    with pytest.raises(Conflict):
        await core.drafts.change(draft.id, virtual_id=BIRD)
    assert draft.virtual_id == MATRIX
    await core.drafts.change(draft.id, virtual_id=None)
    assert (draft.virtual_id, draft.light_lost) == (None, None)
    assert not _light(core, MATRIX).runs


async def test_a_definition_and_a_light_in_one_request(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The definition is tried on the light that it is for, and only there."""
    draft = await _start(core)
    tried = MagicMock(return_value=Pace.HALF_SIZE)
    monkeypatch.setattr(drafts, "try_out", tried)
    monkeypatch.setattr(BuiltEffect, "try_out", MagicMock(side_effect=TooHeavy("a")))
    blue = _solid("#0000ff")
    _notices(core, draft)
    await core.drafts.change(draft.id, description=blue, virtual_id=MATRIX, name="Sea")
    tried.assert_called_once()
    assert tried.call_args.args[1] == grid_of(_light(core, MATRIX))
    assert draft.effect.status.pace is Pace.HALF_SIZE
    assert (draft.virtual_id, draft.revision, draft.name) == (MATRIX, 2, "Sea")
    assert not _light(core).runs
    assert _next_color(_light(core, MATRIX)) == BLUE
    assert _notices(core, draft) == ["changed"]


@pytest.mark.parametrize(
    ("virtual_id", "error"),
    [(MATRIX, Invalid), (EMPTY, Conflict), (VirtualId("nowhere"), NotFound)],
)
async def test_nothing_of_a_refused_request_is_taken(
    core: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    virtual_id: VirtualId,
    error: type[Exception],
) -> None:
    """The definition is fine where the draft is, but not where it is to go."""
    draft = await _start(core)
    end = draft.end_timer
    monkeypatch.setattr(drafts, "try_out", MagicMock(side_effect=TooHeavy("a")))
    with pytest.raises(error):
        await core.drafts.change(
            draft.id,
            description=_solid("#0000ff"),
            virtual_id=virtual_id,
            name="Blue",
            duration_s=5,
        )
    assert (draft.virtual_id, draft.revision) == (BIRD, 1)
    assert (draft.name, draft.duration_s) == (None, 60)
    assert draft.end_timer is end
    assert _next_color(_light(core)) == RED


async def test_a_light_that_goes_while_it_is_tried_leaves_all_as_it_was(
    core: MagicMock, checking_takes_long: threading.Event
) -> None:
    draft = await _start(core, virtual_id=None)
    sent = core.drafts.change(
        draft.id, description=_solid("#0000ff"), virtual_id=BIRD, name="Blue"
    )
    change = asyncio.create_task(sent)
    await asyncio.sleep(0)
    core.virtuals.remove(BIRD)
    checking_takes_long.set()
    with pytest.raises(NotFound):
        await change
    assert (draft.virtual_id, draft.revision, draft.name) == (None, 1, None)


async def test_the_light_that_it_is_on_is_no_new_one(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A client can send it each time, and nobody asks again whether it is free."""
    draft = await _start(core)
    refusal = MagicMock(side_effect=Conflict("taken"))
    monkeypatch.setattr(core.virtuals, "can_show_draft", refusal)
    blue = _solid("#0000ff")
    await core.drafts.change(draft.id, description=blue, virtual_id=BIRD)
    assert (draft.virtual_id, draft.revision) == (BIRD, 2)
    assert _next_color(_light(core)) == BLUE


async def test_a_definition_for_no_light_is_tried_in_the_shape_that_it_will_have(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """And not on the light that the draft leaves."""
    draft = await _start(core)
    shape = shape_of(_light(core))
    tried = MagicMock(return_value=Pace.HALF_SIZE)
    monkeypatch.setattr(drafts, "try_out", tried)
    monkeypatch.setattr(BuiltEffect, "try_out", MagicMock(side_effect=TooHeavy("a")))
    await core.drafts.change(draft.id, description=_solid("#0000ff"), virtual_id=None)
    tried.assert_called_once()
    assert tried.call_args.args[1] == grid_of(Screen(shape))
    assert draft.effect.status.pace is Pace.HALF_SIZE
    assert (draft.virtual_id, draft.revision, draft.shape) == (None, 2, shape)
    assert not _light(core).runs


async def test_all_of_it_in_one_request(core: MagicMock) -> None:
    draft = await _start(core)
    _notices(core, draft)
    await core.drafts.change(
        draft.id, description=_solid("#0000ff"), virtual_id=None, shape=STRIP
    )
    assert (draft.virtual_id, draft.revision, draft.shape) == (None, 2, STRIP)
    assert _notices(core, draft) == ["changed"]
    await _until_drawn(_watch(core, draft), _all_of(1, 10, BLUE))


async def test_a_light_is_not_left_for_a_shape_that_takes_too_long(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = await _start(core)
    _refuse(monkeypatch, TooHeavy("a"))
    with pytest.raises(Invalid) as refused:
        await core.drafts.change(draft.id, virtual_id=None, shape=STRIP)
    assert refused.value.loc == ("body", "shape")
    assert (draft.virtual_id, draft.own_shape) == (BIRD, None)
    assert _next_color(_light(core)) == RED


async def test_without_a_shape_of_its_own_it_takes_that_of_its_light(
    core: MagicMock,
) -> None:
    draft = await core.drafts.create(_solid("#ff0000"), duration_s=60, shape=STRIP)
    _notices(core, draft)
    await core.drafts.change(draft.id, shape=None)
    assert draft.shape == STRIP  # until a light gives it another
    assert _notices(core, draft) == []
    await core.drafts.change(draft.id, virtual_id=BIRD)
    await core.drafts.change(draft.id, virtual_id=None)
    assert draft.shape == shape_of(_light(core))


async def test_a_shape_of_its_own_that_goes_takes_its_problem_along(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The definition fits the light, but not the shape for afterwards."""
    draft = await _start(core)
    await core.drafts.change(draft.id, shape=STRIP)
    monkeypatch.setattr(drafts, "try_out", MagicMock(side_effect=TooHeavy("a")))
    await core.drafts.change(draft.id, description=_solid("#0000ff"))
    assert key_of(draft.screen_problem) == TOO_SLOW_AT_THIS_SIZE
    await core.drafts.change(draft.id, shape=None)
    assert draft.screen_problem is None
    await core.drafts.change(draft.id, virtual_id=None)
    await _until_drawn(
        _watch(core, draft), _all_of(1, shape_of(_light(core)).pixel_count, BLUE)
    )


async def test_the_later_of_two_requests_counts_for_each_thing(
    core: MagicMock, checking_takes_long: threading.Event
) -> None:
    """The later one moves the draft, and the earlier one brings the definition."""
    draft = await _start(core, virtual_id=None)
    blue = _solid("#0000ff")
    earlier = asyncio.create_task(
        core.drafts.change(draft.id, description=blue, virtual_id=BIRD)
    )
    await asyncio.sleep(0)
    await core.drafts.change(draft.id, virtual_id=None)
    checking_takes_long.set()
    await earlier
    assert (draft.virtual_id, draft.description, draft.revision) == (None, blue, 2)
    assert not _light(core).runs


async def test_the_later_of_two_shapes_counts(
    core: MagicMock, checking_takes_long: threading.Event
) -> None:
    draft = await _start(core, virtual_id=None)
    earlier = asyncio.create_task(core.drafts.change(draft.id, shape=STRIP))
    await asyncio.sleep(0)
    await core.drafts.change(draft.id, shape=None)
    checking_takes_long.set()
    await earlier
    assert draft.own_shape is None


async def test_a_shape_that_went_meanwhile_leaves_no_problem(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The definition is too slow for the shape that the draft had when it came."""
    go_on = threading.Event()

    def try_out(*_arguments: object) -> Pace:
        assert go_on.wait(5)
        raise TooHeavy("a")

    draft = await _start(core)
    await core.drafts.change(draft.id, shape=STRIP)
    monkeypatch.setattr(drafts, "try_out", try_out)
    earlier = asyncio.create_task(
        core.drafts.change(draft.id, description=_solid("#0000ff"))
    )
    await asyncio.sleep(0)
    await core.drafts.change(draft.id, shape=None)
    go_on.set()
    await earlier
    assert draft.screen_problem is None
    await core.drafts.change(draft.id, virtual_id=None)
    assert draft.frames is not None


@pytest.fixture
def blue_waits_and_is_too_slow_for_bird(
    monkeypatch: pytest.MonkeyPatch,
) -> threading.Event:
    """Trying blue out waits until this is set. It fits MATRIX, and is too slow for
    BIRD, which has 50 pixels."""
    go_on = threading.Event()

    def try_out(version: Version, grid: Grid, *_arguments: object) -> Pace:
        if version.description == _solid("#0000ff"):
            assert go_on.wait(5)
            if grid.columns == 50:
                raise TooHeavy("a")
        return Pace.FULL

    monkeypatch.setattr(drafts, "try_out", try_out)
    monkeypatch.setattr("ledfx.effect_builder.effect.try_out", try_out)
    return go_on


async def test_a_definition_is_tried_on_the_light_that_a_later_request_chose(
    core: MagicMock, blue_waits_and_is_too_slow_for_bird: threading.Event
) -> None:
    draft = await _start(core, virtual_id=None)
    earlier = asyncio.create_task(
        core.drafts.change(
            draft.id, description=_solid("#0000ff"), virtual_id=MATRIX, name="Blue"
        )
    )
    await asyncio.sleep(0)
    await core.drafts.change(draft.id, virtual_id=BIRD)
    blue_waits_and_is_too_slow_for_bird.set()
    with pytest.raises(Invalid):
        await earlier
    assert (draft.virtual_id, draft.name) == (BIRD, None)
    assert draft.description == _solid("#ff0000")
    assert _next_color(_light(core)) == RED


async def test_a_move_does_not_wait_until_somebody_stops_dragging(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each definition that is taken makes the move try its light again. That takes
    longer than the time until the next one."""

    def try_out(_version: Version, grid: Grid, *_arguments: object) -> Pace:
        if grid.columns == 50:
            time.sleep(0.05)
        return Pace.FULL

    draft = await _start(core, virtual_id=MATRIX)
    monkeypatch.setattr(drafts, "try_out", try_out)
    monkeypatch.setattr("ledfx.effect_builder.effect.try_out", try_out)
    move = asyncio.create_task(core.drafts.change(draft.id, virtual_id=BIRD))
    shade = 0
    async with asyncio.timeout(3):
        while not move.done():
            shade = (shade + 1) % 256
            await core.drafts.change(draft.id, description=_solid(f"#0000{shade:02x}"))
    assert draft.virtual_id == BIRD
    assert draft.description == _solid(f"#0000{shade:02x}")


async def test_a_definition_does_not_wait_until_the_shape_stays(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    blue = _solid("#0000ff")

    def try_out(version: Version, *_arguments: object) -> Pace:
        if version.description == blue:
            time.sleep(0.05)
        return Pace.FULL

    draft = await _start(core, virtual_id=MATRIX)
    monkeypatch.setattr(drafts, "try_out", try_out)
    monkeypatch.setattr("ledfx.effect_builder.effect.try_out", try_out)
    change = asyncio.create_task(core.drafts.change(draft.id, description=blue))
    shape = Shape(pixel_count=1, rows=1)
    async with asyncio.timeout(3):
        while not change.done():
            shape = Shape(shape.pixel_count + 1, rows=1)
            await core.drafts.change(draft.id, shape=shape)
    assert (draft.description, draft.own_shape) == (blue, shape)


async def test_what_was_tried_on_another_light_meanwhile_does_not_count(
    core: MagicMock, assets: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The draft goes away and comes back while a definition for BIRD is checked,
    which is too slow there."""
    picture = _node("picture", image="a.png")
    has_moved, on_matrix, is_tried = (
        asyncio.Event(),
        threading.Event(),
        threading.Event(),
    )
    load = core.pictures.load

    async def slowly(srcs: set[str]) -> object:
        if srcs:
            await has_moved.wait()
        return await load(srcs)

    def try_out(version: Version, grid: Grid, *_arguments: object) -> Pace:
        if version.description == picture:
            if grid.columns == 50:
                raise TooHeavy("a")
            is_tried.set()
            assert on_matrix.wait(5)
        return Pace.FULL

    draft = await _start(core)
    monkeypatch.setattr(core.pictures, "load", slowly)
    monkeypatch.setattr(drafts, "try_out", try_out)
    monkeypatch.setattr("ledfx.effect_builder.effect.try_out", try_out)
    change = asyncio.create_task(core.drafts.change(draft.id, description=picture))
    await asyncio.sleep(0)
    await core.drafts.change(draft.id, virtual_id=MATRIX)
    has_moved.set()
    assert await asyncio.to_thread(is_tried.wait, 5)
    await core.drafts.change(draft.id, virtual_id=BIRD)
    on_matrix.set()
    with pytest.raises(Invalid):
        await change
    assert draft.description == _solid("#ff0000")


async def test_a_definition_is_tried_in_the_shape_that_the_last_light_had(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The draft goes to MATRIX while one is checked that takes it off its light."""
    blue, red_goes_on, blue_goes_on = (
        _solid("#0000ff"),
        threading.Event(),
        threading.Event(),
    )

    def try_out(version: Version, grid: Grid, *_arguments: object) -> Pace:
        if version.description != blue:
            assert red_goes_on.wait(5)
        elif grid.columns == 64:
            raise TooHeavy("a")
        else:
            assert blue_goes_on.wait(5)
        return Pace.FULL

    draft = await _start(core)
    monkeypatch.setattr(drafts, "try_out", try_out)
    move = asyncio.create_task(core.drafts.change(draft.id, virtual_id=MATRIX))
    await asyncio.sleep(0)
    change = asyncio.create_task(
        core.drafts.change(draft.id, description=blue, virtual_id=None)
    )
    await asyncio.sleep(0)
    red_goes_on.set()
    await move
    blue_goes_on.set()
    with pytest.raises(Invalid):
        await change
    assert (draft.virtual_id, draft.description) == (MATRIX, _solid("#ff0000"))


@pytest.mark.parametrize(
    ("earlier", "later"),
    [
        ({"description": _solid("#0000ff")}, {"description": _solid("#00ff00")}),
        ({"shape": STRIP}, {"shape": None}),
    ],
    ids=["definition", "shape"],
)
async def test_what_a_later_request_has_replaced_is_not_refused(
    core: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    earlier: DraftChanges,
    later: DraftChanges,
) -> None:
    draft = await _start(core)
    go_on, is_tried = threading.Event(), threading.Event()

    def try_out(version: Version, grid: Grid, *_arguments: object) -> Pace:
        if version.description == earlier.get("description") or grid.columns == 10:
            is_tried.set()
            assert go_on.wait(5)
            raise TooHeavy("a")
        return Pace.FULL

    monkeypatch.setattr(drafts, "try_out", try_out)
    monkeypatch.setattr("ledfx.effect_builder.effect.try_out", try_out)
    change = asyncio.create_task(core.drafts.change(draft.id, **earlier))
    assert await asyncio.to_thread(is_tried.wait, 5)
    await core.drafts.change(draft.id, **later)
    go_on.set()
    await change
    assert draft.description == later.get("description", _solid("#ff0000"))
    assert draft.own_shape is None


async def test_a_draft_can_end_while_it_is_tried_on_a_new_light(
    core: MagicMock, checking_takes_long: threading.Event
) -> None:
    checking_takes_long.set()
    draft = await _start(core, virtual_id=None)
    checking_takes_long.clear()
    move = asyncio.create_task(core.drafts.change(draft.id, virtual_id=BIRD))
    await asyncio.sleep(0.01)
    core.drafts.end(draft.id)
    checking_takes_long.set()
    with pytest.raises(NotFound):
        await move
    assert _light(core).draft is None


async def test_a_draft_can_end_while_it_is_tried_again(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    blue = _solid("#0000ff")
    goes_on = {50: threading.Event(), 64: threading.Event()}
    is_tried = {50: threading.Event(), 64: threading.Event()}

    def try_out(version: Version, grid: Grid, *_arguments: object) -> Pace:
        if version.description == blue:
            is_tried[grid.columns].set()
            assert goes_on[grid.columns].wait(5)
        return Pace.FULL

    draft = await _start(core)
    monkeypatch.setattr(drafts, "try_out", try_out)
    monkeypatch.setattr("ledfx.effect_builder.effect.try_out", try_out)
    change = asyncio.create_task(core.drafts.change(draft.id, description=blue))
    assert await asyncio.to_thread(is_tried[50].wait, 5)
    await core.drafts.change(draft.id, virtual_id=MATRIX)
    goes_on[50].set()
    assert await asyncio.to_thread(is_tried[64].wait, 5)
    core.drafts.end(draft.id)
    goes_on[64].set()
    with pytest.raises(NotFound):
        await change
    assert draft.description == _solid("#ff0000")


async def test_a_color_that_is_deleted_while_a_change_waits_for_its_turn(
    core: MagicMock,
) -> None:
    color = core.palette.colors.create("Mine", "#0000ff")
    draft = await _start(core)
    async with draft.turn:
        change = asyncio.create_task(
            core.drafts.change(draft.id, description=_solid(color.id))
        )
        while not draft.turn._waiters:
            await asyncio.sleep(0.001)
        core.palette.colors.delete(color.id)
    await change
    assert draft.description == _solid("#0000ff")
    assert _next_color(_light(core)) == BLUE


async def test_a_light_that_the_draft_has_left_refuses_nothing(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Blue is too slow for BIRD, where the draft was when blue came."""
    blue, go_on, is_tried = _solid("#0000ff"), threading.Event(), threading.Event()

    def try_out(version: Version, grid: Grid, *_arguments: object) -> Pace:
        if version.description == blue and grid.columns == 50:
            is_tried.set()
            assert go_on.wait(5)
            raise TooHeavy("a")
        return Pace.FULL

    draft = await _start(core)
    monkeypatch.setattr(drafts, "try_out", try_out)
    monkeypatch.setattr("ledfx.effect_builder.effect.try_out", try_out)
    change = asyncio.create_task(core.drafts.change(draft.id, description=blue))
    assert await asyncio.to_thread(is_tried.wait, 5)
    await core.drafts.change(draft.id, virtual_id=MATRIX)
    go_on.set()
    await change
    assert (draft.virtual_id, draft.description) == (MATRIX, blue)


async def test_a_renewal_that_waits_for_its_turn_comes_in_time(core: MagicMock) -> None:
    draft = await _start(core)
    async with draft.turn:
        renewal = asyncio.create_task(core.drafts.change(draft.id))
        await asyncio.sleep(0)
        core.drafts._time_is_up(draft)
        busy_until = draft.end_timer
    assert await renewal is draft
    assert busy_until is not None and busy_until.cancelled()
    core.drafts._time_is_up(draft)
    assert core.drafts.all() == []


async def test_a_definition_is_tried_where_the_draft_is_drawn(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On the screen, from where it is now, and not on another one from the start."""
    draft = await core.drafts.create(_solid("#ff0000"), duration_s=60, shape=STRIP)
    where_it_is, from_the_start = MagicMock(return_value=Pace.FULL), MagicMock()
    monkeypatch.setattr("ledfx.effect_builder.effect.try_out", where_it_is)
    monkeypatch.setattr(drafts, "try_out", from_the_start)
    await core.drafts.change(draft.id, description=_solid("#0000ff"))
    where_it_is.assert_called_once()
    from_the_start.assert_not_called()


async def test_a_definition_is_tried_though_the_one_before_was_stopped_meanwhile(
    core: MagicMock, assets: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The one before turned out too slow on the screen while a picture was read."""
    draft = await core.drafts.create(_solid("#ff0000"), duration_s=60, shape=STRIP)
    load = core.pictures.load

    async def stops_it_meanwhile(srcs: set[str]) -> object:
        core.drafts._stop_on_screen(draft.id, draft.effect)
        return await load(srcs)

    monkeypatch.setattr(core.pictures, "load", stops_it_meanwhile)
    monkeypatch.setattr(drafts, "try_out", MagicMock(side_effect=TooHeavy("a")))
    with pytest.raises(Invalid):
        await core.drafts.change(draft.id, description=_node("picture", image="a.png"))
    assert draft.description == _solid("#ff0000")


async def test_a_move_tries_the_definition_that_came_meanwhile(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Red fits everywhere, but blue is too slow for BIRD, which has 50 pixels."""
    blue = _solid("#0000ff")
    red_goes_on = threading.Event()
    red_is_tried = threading.Event()

    def try_out(version: Version, grid: Grid, *_arguments: object) -> Pace:
        if version.description != blue:
            red_is_tried.set()
            assert red_goes_on.wait(5)
        elif grid.columns == 50:
            raise TooHeavy("a")
        return Pace.FULL

    draft = await _start(core, virtual_id=MATRIX)
    monkeypatch.setattr(drafts, "try_out", try_out)
    monkeypatch.setattr("ledfx.effect_builder.effect.try_out", try_out)
    move = asyncio.create_task(core.drafts.change(draft.id, virtual_id=BIRD))
    assert await asyncio.to_thread(red_is_tried.wait, 5)
    await core.drafts.change(draft.id, description=blue)
    red_goes_on.set()
    with pytest.raises(Conflict):
        await move
    assert (draft.virtual_id, draft.description) == (MATRIX, blue)


async def test_a_draft_can_lose_its_name(core: MagicMock) -> None:
    draft = await _start(core)
    await core.drafts.change(draft.id, name="Wave")
    _notices(core, draft)
    await core.drafts.change(draft.id, name=None)
    assert draft.name is None
    assert _notices(core, draft) == ["changed"]


async def test_a_light_of_gaps_only_can_not_show_a_draft(core: MagicMock) -> None:
    add_virtual(core, "gaps", "Gaps", [["gap", 0, 9, False]])
    with refused_with(Conflict, "light_without_lamps"):
        await _start(core, virtual_id=VirtualId("gaps"))


async def test_a_light_whose_device_is_missing_leaves_it_where_it_is(
    core: MagicMock,
) -> None:
    draft = await _start(core)
    add_virtual(core, "lost", "Lost", [["no such device", 0, 9, False]])
    with refused_with(Conflict, "light_without_devices"):
        await core.drafts.change(draft.id, virtual_id=VirtualId("lost"))
    assert draft.virtual_id == BIRD
    assert _next_color(_light(core)) == RED


@pytest.mark.parametrize("later", [None, BIRD, MATRIX])
async def test_the_later_of_two_moves_counts(
    core: MagicMock, checking_takes_long: threading.Event, later: VirtualId | None
) -> None:
    draft = await _start(core, virtual_id=None)
    core.virtuals.show_draft(BIRD, draft.effect, MagicMock())
    draft.virtual_id = BIRD
    add_virtual(core, "other", "Other", [["strip", 10, 49, False]])
    earlier = asyncio.create_task(
        core.drafts.change(draft.id, virtual_id=VirtualId("other"))
    )
    await asyncio.sleep(0)
    move = asyncio.create_task(core.drafts.change(draft.id, virtual_id=later))
    await asyncio.sleep(0)
    checking_takes_long.set()
    await asyncio.gather(earlier, move)
    assert draft.virtual_id == later
    showing = [virtual.id for virtual in core.virtuals.values() if virtual.draft]
    assert showing == ([] if later is None else [later])


async def test_a_later_move_that_is_refused_leaves_the_earlier_one(
    core: MagicMock, checking_takes_long: threading.Event
) -> None:
    draft = await _start(core, virtual_id=None)
    earlier = asyncio.create_task(core.drafts.change(draft.id, virtual_id=MATRIX))
    await asyncio.sleep(0)
    with pytest.raises(Conflict):
        await core.drafts.change(draft.id, virtual_id=EMPTY)
    checking_takes_long.set()
    await earlier
    assert draft.virtual_id == MATRIX


async def test_a_color_that_is_changed_while_a_new_draft_is_checked(
    core: MagicMock, checking_takes_long: threading.Event
) -> None:
    color = core.palette.colors.create("Mine", "#ff0000")
    start = asyncio.create_task(
        core.drafts.create(_solid(color.id), duration_s=60, virtual_id=BIRD)
    )
    await asyncio.sleep(0)
    core.palette.colors.update(color.id, value="#0000ff")
    checking_takes_long.set()
    await start
    assert _next_color(_light(core)) == BLUE


async def test_a_color_that_is_changed_while_a_change_is_checked(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    color = core.palette.colors.create("Mine", "#ff0000")
    draft = await _start(core, "#00ff00")
    go_on = threading.Event()

    def try_out(*_arguments: object) -> Pace:
        assert go_on.wait(5)
        return Pace.FULL

    monkeypatch.setattr(BuiltEffect, "try_out", try_out)
    change = asyncio.create_task(
        core.drafts.change(draft.id, description=_solid(color.id))
    )
    await asyncio.sleep(0)
    core.palette.colors.update(color.id, value="#0000ff")
    go_on.set()
    await change
    assert _next_color(_light(core)) == BLUE


async def test_the_drawing_thread_waits_while_a_draft_changes(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = await _start(core)
    held: list[bool] = []
    go_over_to = BuiltEffect.go_over_to

    def watched(effect: BuiltEffect, version: Version, pace: Pace | None) -> None:
        held.append(effect.lock.locked())
        go_over_to(effect, version, pace)

    monkeypatch.setattr(BuiltEffect, "go_over_to", watched)
    await core.drafts.change(draft.id, description=_solid("#0000ff"))
    assert held == [True]


async def test_a_color_that_is_changed_in_the_palette(core: MagicMock) -> None:
    color = core.palette.colors.create("Mine", "#ff0000")
    draft = await core.drafts.create(_solid(color.id), duration_s=60, virtual_id=BIRD)
    core.palette.colors.update(color.id, value="#0000ff")
    assert _next_color(_light(core)) == BLUE
    assert draft.revision == draft.effect.status.revision == 1


async def test_a_color_that_is_deleted(core: MagicMock) -> None:
    """The draft keeps it, and so does the effect that it is saved as."""
    color = core.palette.colors.create("Mine", "#ff0000")
    draft = await core.drafts.create(_solid(color.id), duration_s=60, virtual_id=BIRD)
    _notices(core, draft)
    core.palette.colors.delete(color.id)
    assert _notices(core, draft) == ["changed"]
    assert draft.description.document == _solid("#ff0000").document
    assert _next_color(_light(core)) == RED
    core.drafts.save(draft.id, name="Mine")
    assert _next_color(_light(core)) == RED


@pytest.mark.parametrize("shown_on", [BIRD, None])
@pytest.mark.parametrize("is_new", [True, False])
async def test_a_color_that_is_deleted_while_a_picture_is_read(
    core: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    shown_on: VirtualId | None,
    is_new: bool,
) -> None:
    """The draft keeps it, as one that is there already does. Also in a node that
    isn't drawn."""
    color = core.palette.colors.create("Mine", "#ff0000")
    description = read_description(
        {
            "version": 1,
            "nodes": [
                {"id": "a", "type": "solid", "params": {"color": color.id}},
                {"id": "b", "type": "solid", "params": {"color": color.id}},
            ],
            "output": "a",
        }
    )
    draft = None if is_new else await _start(core, "#00ff00", shown_on)
    has_read = asyncio.Event()

    async def load(_srcs: object) -> dict[str, None]:
        await has_read.wait()
        return {}

    monkeypatch.setattr(core.pictures, "load", load)
    sent = asyncio.create_task(
        core.drafts.create(description, duration_s=60, virtual_id=shown_on)
        if draft is None
        else core.drafts.change(draft.id, description=description)
    )
    await asyncio.sleep(0)
    core.palette.colors.delete(color.id)
    has_read.set()
    draft = await sent
    colors = [node.params.color for node in draft.description.nodes]
    assert colors == ["#ff0000", "#ff0000"]
    if shown_on is None:
        await core.drafts.change(draft.id, virtual_id=BIRD)
    assert _next_color(_light(core)) == RED
    assert core.drafts._being_checked == []


@pytest.mark.parametrize("is_new", [True, False])
async def test_a_color_that_is_deleted_while_a_definition_is_tried_out(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch, is_new: bool
) -> None:
    color = core.palette.colors.create("Mine", "#ff0000")
    draft = None if is_new else await _start(core, "#00ff00")
    has_begun, go_on = asyncio.Event(), threading.Event()

    def try_out(*_arguments: object) -> Pace:
        core.loop.call_soon_threadsafe(has_begun.set)
        assert go_on.wait(5)
        return Pace.FULL

    monkeypatch.setattr(drafts, "try_out", try_out)
    monkeypatch.setattr(BuiltEffect, "try_out", try_out)
    sent = asyncio.create_task(
        core.drafts.create(_solid(color.id), duration_s=60, virtual_id=BIRD)
        if draft is None
        else core.drafts.change(draft.id, description=_solid(color.id))
    )
    await has_begun.wait()
    core.palette.colors.delete(color.id)
    go_on.set()
    draft = await sent
    assert draft.description.document == _solid("#ff0000").document
    assert _next_color(_light(core)) == RED


@pytest.mark.parametrize("change", ["definition", "color"])
async def test_what_changes_while_a_failed_draft_is_checked_counts(
    core: MagicMock, checking_takes_long: threading.Event, change: str
) -> None:
    color = core.palette.colors.create("Mine", "#ff0000")
    draft = await core.drafts.create(_solid(color.id), duration_s=60)
    draft.effect._dark = True
    draft.effect._status = draft.effect._present_status()
    move = asyncio.create_task(core.drafts.change(draft.id, virtual_id=BIRD))
    await asyncio.sleep(0)
    if change == "definition":
        await core.drafts.change(draft.id, description=_solid("#0000ff"))
    else:
        core.palette.colors.update(color.id, value="#0000ff")
    checking_takes_long.set()
    await move
    assert _next_color(_light(core)) == BLUE
    assert draft.effect.status.revision == draft.revision


async def test_a_failed_draft_moves_with_the_present_colors(
    core: MagicMock, checking_takes_long: threading.Event
) -> None:
    """A color changed while it was checked for the new light, and it failed again."""
    color = core.palette.colors.create("Mine", "#ff0000")
    draft = await core.drafts.create(_solid(color.id), duration_s=60)
    move = asyncio.create_task(core.drafts.change(draft.id, virtual_id=BIRD))
    await asyncio.sleep(0)
    core.palette.colors.update(color.id, value="#0000ff")
    draft.effect._dark = True
    draft.effect._status = draft.effect._present_status()
    checking_takes_long.set()
    await move
    assert _next_color(_light(core)) == BLUE


async def test_a_change_that_fails_while_the_draft_moves_is_tried_on_the_new_light(
    core: MagicMock,
    checking_takes_long: threading.Event,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """What was checked for the new light at first is the definition before it."""
    draft = await _start(core, virtual_id=None)
    core.virtuals.show_draft(BIRD, draft.effect, MagicMock())
    draft.virtual_id = BIRD
    move = asyncio.create_task(core.drafts.change(draft.id, virtual_id=MATRIX))
    await asyncio.sleep(0)
    draft.description = _solid("#0000ff")  # a change whose own check was quicker
    draft.revision = 2
    failing = version_of(draft.description, core.palette)
    draft.effect.show_revision(2, failing, None)
    _break(monkeypatch, failing)
    draw_frame(_light(core))
    assert draft.effect.status.is_dark
    checking_takes_long.set()
    await move
    assert _next_color(_light(core, MATRIX)) == BLUE
    assert draft.is_drawn_as_it_is


async def test_a_color_that_is_changed_after_it_failed(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The definition is tried again, so what was told of it no longer holds."""
    color = core.palette.colors.create("Mine", "#00ff00")
    draft = await _start(core)
    assert _next_color(_light(core)) == RED
    await core.drafts.change(draft.id, description=_solid(color.id))
    _break(monkeypatch, draft.effect.running)
    assert _next_color(_light(core)) == RED
    await _looked_at()
    assert draft.effect.status.failure is not None
    _notices(core, draft)
    core.palette.colors.update(color.id, value="#0000ff")
    assert draft.effect.status.failure is None
    assert _notices(core, draft) == ["changed"]
    core.palette.colors.update(color.id, value="#0000fe")
    assert _notices(core, draft) == []


# ---- what goes wrong while it is shown -------------------------------------------


async def _looked_at() -> None:
    """The drawing thread hands its news to the loop."""
    await asyncio.sleep(0)


async def test_a_definition_that_fails_gives_way_to_the_one_before(
    core: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    draft = await _start(core)
    assert _next_color(_light(core)) == RED
    await core.drafts.change(draft.id, description=_solid("#0000ff"))
    _notices(core, draft)
    _break(monkeypatch, draft.effect.running)
    assert _next_color(_light(core)) == RED
    await _looked_at()
    assert _notices(core, draft) == ["changed"]
    status = draft.effect.status
    assert (draft.revision, status.revision) == (2, 1)
    assert status.failure is not None
    assert draft.virtual_id == BIRD
    with refused_with(Conflict, "tried_out_effect_not_drawable"):
        core.drafts.save(draft.id, name="Broken")
    assert _light(core).draft is draft.effect


async def test_one_that_can_not_go_on_gives_the_light_back(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    core.virtuals.set_effect(BIRD, _saved(core, "#00ff00"), cfg({}))
    draft = await _start(core)
    _break(monkeypatch, draft.effect.running)
    assert _next_color(_light(core)) == GREEN  # in the same frame
    await _looked_at()
    assert (draft.virtual_id, draft.light_lost) == (None, LightLost.FAILED)
    assert _light(core).draft is None


async def test_one_that_takes_too_long_gives_the_light_back(core: MagicMock) -> None:
    draft = await _start(core)
    draft.effect._pace.too_slow = True
    _next_color(_light(core))
    await _looked_at()
    assert (draft.virtual_id, draft.light_lost) == (None, LightLost.TOO_SLOW)


async def test_one_that_failed_draws_at_once_on_another_light(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = await _start(core)
    _next_color(_light(core))
    draft.effect._memory.seconds = 12.0
    _break(monkeypatch, draft.effect.running)
    draw_frame(_light(core))
    await _looked_at()
    assert draft.virtual_id is None
    await core.drafts.change(draft.id, virtual_id=MATRIX)
    assert _next_color(_light(core, MATRIX)) == RED
    await _looked_at()
    assert (draft.virtual_id, draft.light_lost) == (MATRIX, None)
    assert draft.effect.status.failure is None
    assert draft.effect._memory.seconds >= 12.0


async def test_one_that_took_too_long_is_judged_anew_on_another_light(
    core: MagicMock,
) -> None:
    draft = await _start(core)
    draft.effect._pace.too_slow = True
    _next_color(_light(core))
    await _looked_at()
    assert draft.light_lost is LightLost.TOO_SLOW
    await core.drafts.change(draft.id, virtual_id=MATRIX)
    assert not draft.effect.status.too_slow, "before its first frame there"
    _next_color(_light(core, MATRIX))
    await _looked_at()
    assert not draft.effect.status.too_slow
    assert draft.virtual_id == MATRIX


async def test_so_is_the_version_before_that_it_goes_back_to(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = await _start(core)
    _next_color(_light(core))
    draft.effect._pace.too_slow = True
    await core.drafts.change(draft.id, description=_solid("#0000ff"))
    _break(monkeypatch, draft.effect.running)
    await core.drafts.change(draft.id, virtual_id=MATRIX)
    assert _next_color(_light(core, MATRIX)) == RED
    await _looked_at()
    assert not draft.effect.status.too_slow
    assert draft.virtual_id == MATRIX


async def test_a_change_that_failed_is_drawn_on_another_light(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The version before it was drawn meanwhile."""
    draft = await _start(core)
    _next_color(_light(core))
    await core.drafts.change(draft.id, description=_solid("#0000ff"))
    _break(monkeypatch, draft.effect.running)
    assert _next_color(_light(core)) == RED
    await core.drafts.change(draft.id, virtual_id=MATRIX)
    assert _next_color(_light(core, MATRIX)) == BLUE
    assert draft.effect.status.failure is None
    core.drafts.save(draft.id, name="Blue")


async def test_nobody_sees_half_of_what_a_frame_changes(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = await _start(core)
    working = draft.effect.running
    assert _next_color(_light(core)) == RED
    await core.drafts.change(draft.id, description=_solid("#0000ff"))
    before = draft.effect.status
    _break(monkeypatch, draft.effect.running)
    in_the_frame: list[object] = []
    draw = working.on

    def on(grid: Grid) -> Program:
        in_the_frame.append(draft.effect.status)
        return draw(grid)

    monkeypatch.setattr(working, "on", on)
    assert _next_color(_light(core)) == RED
    assert in_the_frame == [before]
    assert draft.effect.status != before


async def test_a_slower_pace_is_told(core: MagicMock) -> None:
    draft = await _start(core)
    _notices(core, draft)
    draft.effect._pace.pace = Pace.HALF_SIZE
    _next_color(_light(core))
    _next_color(_light(core))
    await _looked_at()
    assert _notices(core, draft) == ["changed"]
    assert draft.virtual_id == BIRD


# ---- its end -------------------------------------------------------------------


async def test_it_ends_when_nobody_renews_it(
    core: MagicMock, pass_time: PassTime
) -> None:
    draft = await _start(core)
    for _ in range(3):
        await pass_time(40)
        await core.drafts.change(draft.id)
    assert core.drafts.all() == [draft]
    _notices(core, draft)
    await pass_time(61)
    assert core.drafts.all() == []
    assert not _light(core).runs
    assert _notices(core, draft) == ["removed"]
    with pytest.raises(NotFound):
        await core.drafts.change(draft.id)


async def test_moving_it_renews_it(core: MagicMock) -> None:
    draft = await _start(core)
    for virtual_id in (BIRD, None):  # where it is, and elsewhere
        before = draft.end_timer
        assert before is not None
        await core.drafts.change(draft.id, virtual_id=virtual_id)
        assert before.cancelled()
        assert draft.end_timer is not None
        assert not draft.end_timer.cancelled()


async def test_a_new_duration_counts_at_once(
    core: MagicMock, pass_time: PassTime
) -> None:
    draft = await _start(core)
    await core.drafts.change(draft.id, duration_s=20)
    await pass_time(21)
    assert core.drafts.all() == []


async def test_there_is_no_room_for_two_that_are_checked_at_once(
    core: MagicMock, checking_takes_long: threading.Event
) -> None:
    for _ in range(MAX_DRAFTS - 1):
        await _start(core, virtual_id=None)
    both = [asyncio.create_task(_start(core)) for _ in range(2)]
    await asyncio.sleep(0)
    checking_takes_long.set()
    results = await asyncio.gather(*both, return_exceptions=True)
    assert sum(isinstance(result, Conflict) for result in results) == 1
    assert len(core.drafts.all()) == MAX_DRAFTS


async def test_there_are_not_too_many(core: MagicMock) -> None:
    all_drafts = [await _start(core, virtual_id=None) for _ in range(MAX_DRAFTS)]
    with pytest.raises(Conflict):
        await _start(core)
    core.drafts.end(all_drafts[0].id)
    await _start(core)


# ---- saving --------------------------------------------------------------------


def _saved(core: MagicMock, color: str) -> str:
    return core.saved_effects.create(f"Saved {color}", _solid(color)).id


async def test_saving_goes_on_where_the_draft_is(core: MagicMock) -> None:
    slow = replace_model(_light(core).config, transition_time=5)
    _light(core).replace_config(slow)
    draft = await _start(core)
    _next_color(_light(core))
    draft.effect._memory.seconds = 12.0
    _notices(core, draft)

    change = core.drafts.save(draft.id, name="Mine")
    assert _notices(core, draft) == ["removed"]
    assert core.drafts.all() == []
    effect = _effect_of(_light(core))
    assert _light(core).draft is None
    assert (effect.type, effect.NAME) == (change.entry.id, "Mine")
    assert effect._memory.seconds == 12.0
    assert _next_color(_light(core)) == RED  # without a transition
    entry = _light(core).entry
    assert entry is not None and entry.effect is not None
    assert (entry.effect.type, entry.active) == (change.entry.id, True)


async def test_saving_goes_on_with_the_sound_and_the_pace(core: MagicMock) -> None:
    draft = await _start(core)
    _next_color(_light(core))
    shown = draft.effect
    shown._signals = Signals({"bass": 0.5}, {}, np.zeros(0, np.float32))
    shown._heard_at = timeit.default_timer()
    shown._pace.pace = Pace.HALF_SIZE
    core.drafts.save(draft.id, name="Mine")
    effect = _effect_of(_light(core))
    assert effect._signals is shown._signals
    assert effect._heard_at == shown._heard_at
    assert effect._pace.pace is Pace.HALF_SIZE


async def test_saving_in_place_of_a_saved_effect(core: MagicMock) -> None:
    effect_id = _saved(core, "#00ff00")
    core.virtuals.set_effect(BIRD, effect_id, cfg({"brightness": 0.5}))
    core.virtuals.set_effect(MATRIX, effect_id, cfg({}))
    draft = await _start(core, effect_id=effect_id)
    change = core.drafts.save(draft.id, effect_id=effect_id)
    assert (change.entry.name, change.adjusted) == ("Saved #00ff00", [])
    # This light keeps its own settings, and every other one follows.
    assert _next_color(_light(core)) == [127.5, 0.0, 0.0]
    assert _next_color(_light(core, MATRIX)) == RED


async def test_saving_tells_which_settings_no_longer_fit(core: MagicMock) -> None:
    document = {
        "version": 1,
        "nodes": [{"id": "a", "type": "waves", "params": {"speed": 0.2}}],
        "output": "a",
        "dials": [{"id": "speed", "node": "a", "param": "speed"}],
    }
    effect_id = core.saved_effects.create("Waves", read_description(document)).id
    core.virtuals.set_effect(MATRIX, effect_id, cfg({"speed": 0.4}))
    draft = await _start(core, effect_id=effect_id)
    change = core.drafts.save(draft.id, effect_id=effect_id)
    assert change.adjusted == [Holder("virtual", MATRIX)]


async def test_saving_a_draft_that_is_on_no_light(core: MagicMock) -> None:
    draft = await _start(core, virtual_id=None)
    core.drafts.save(draft.id, name="Mine")
    assert not any(virtual.runs for virtual in core.virtuals.values())


async def test_a_refused_save_leaves_the_draft(core: MagicMock) -> None:
    _saved(core, "#00ff00")
    draft = await _start(core)
    with pytest.raises(Conflict):
        core.drafts.save(draft.id, name="saved #00FF00")
    with pytest.raises(Invalid):
        core.drafts.save(draft.id)
    with pytest.raises(NotFound):
        core.drafts.save(draft.id, effect_id="eff_0000000000")
    assert _light(core).draft is draft.effect
    assert core.drafts.all() == [draft]


async def test_a_light_that_refuses_the_saved_effect_keeps_the_draft(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = await _start(core)
    _notices(core, draft)
    refuse = MagicMock(side_effect=Conflict("no"))
    monkeypatch.setattr(core.virtuals, "set_effect", refuse)
    with pytest.raises(Conflict):
        core.drafts.save(draft.id, name="Mine")
    assert _light(core).draft is draft.effect
    assert core.drafts.all() == [draft]
    assert _notices(core, draft) == []
    assert draft.end_timer is not None and not draft.end_timer.cancelled()


async def test_a_light_keeps_its_own_effect_when_the_saved_one_can_not_start(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    light = core.virtuals.set_effect(BIRD, "single_color", cfg({}))
    own = light.active_effect
    draft = await _start(core)
    refuse = MagicMock(side_effect=ValueError("no"))
    monkeypatch.setattr(BuiltEffect, "activate", refuse)
    with pytest.raises(Conflict):
        core.drafts.save(draft.id, name="Mine")
    assert light.draft is draft.effect
    assert light.active_effect is own
    core.drafts.end(draft.id)
    assert light.active_effect is own
    assert light.active


async def test_safe_mode_shows_drafts_and_saves_none(core: MagicMock) -> None:
    enter_safe_mode(core)
    draft = await _start(core)
    with pytest.raises(SafeMode):
        core.drafts.save(draft.id, name="Mine")
    assert _next_color(_light(core)) == RED


async def test_a_draft_of_a_running_effect_goes_on_from_it(core: MagicMock) -> None:
    effect_id = _saved(core, "#00ff00")
    core.virtuals.set_effect(BIRD, effect_id, cfg({}))
    _effect_of(_light(core))._memory.seconds = 12.0
    draft = await _start(core, effect_id=effect_id)
    assert draft.effect._memory.seconds == 12.0
    other = await _start(core)
    assert other.effect._memory.seconds == 0.0
    with pytest.raises(NotFound):
        await _start(core, effect_id="eff_0000000000")


async def test_nothing_of_a_draft_is_stored(core: MagicMock) -> None:
    core.virtuals.set_effect(BIRD, _saved(core, "#00ff00"), cfg({}))

    def stored() -> str:
        return json.dumps(core.config.model_dump(mode="json"))

    before = stored()
    core.config_store.request_save.reset_mock()
    draft = await _start(core)
    await core.drafts.change(draft.id, description=_solid("#0000ff"), name="Secret")
    await core.drafts.change(draft.id, virtual_id=MATRIX)
    await core.drafts.change(draft.id, virtual_id=BIRD)
    core.drafts.end(draft.id)
    assert stored() == before
    core.config_store.request_save.assert_not_called()


# ---- on no light ---------------------------------------------------------------


def _watch(core: MagicMock, draft: Draft, fps: int = 60) -> list[PreviewFrame]:
    """Every frame that a preview of the draft gets from now on."""
    frames: list[PreviewFrame] = []
    stream = PreviewStream(PreviewKind.DRAFT, draft.id, None, fps)
    core.preview_sampler.watch(stream, frames.append)
    core.drafts.draw_for_previews(draft.id)
    return frames


async def _until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.005)


async def _until_drawn(frames: list[PreviewFrame], expected: PreviewFrame) -> None:
    """Others can still be on their way, of what was drawn before."""
    seen = len(frames)
    await _until(lambda: expected in frames[seen:])


def _all_of(rows: int, columns: int, color: list[float]) -> PreviewFrame:
    return PreviewFrame(rows, columns, bytes(map(int, color)) * rows * columns)


async def test_a_draft_on_no_light_is_drawn_for_who_watches(core: MagicMock) -> None:
    draft = await core.drafts.create(
        _solid("#ff0000"), duration_s=60, shape=Shape(pixel_count=50, rows=7)
    )
    assert draft.effect.status.shape == Shape(pixel_count=49, rows=7)
    frames = _watch(core, draft)
    await _until_drawn(frames, _all_of(7, 7, RED))
    await core.drafts.change(draft.id, description=_solid("#0000ff"))
    await _until_drawn(frames, _all_of(7, 7, BLUE))
    await core.drafts.change(draft.id, shape=STRIP)
    await _until_drawn(frames, _all_of(1, 10, BLUE))


async def test_it_is_not_drawn_while_nobody_watches(core: MagicMock) -> None:
    draft = await core.drafts.create(_solid("#ff0000"), duration_s=60, shape=STRIP)
    assert draft.frames is not None
    await _until(lambda: not core.drawing.is_drawn(draft.frames))
    frames: list[PreviewFrame] = []
    stream = PreviewStream(PreviewKind.DRAFT, draft.id, None, 60)
    stop = core.preview_sampler.watch(stream, frames.append)
    core.drafts.draw_for_previews(draft.id)
    await _until(lambda: bool(frames))
    stop()
    await _until(lambda: not core.drawing.is_drawn(draft.frames))


async def test_a_preview_goes_on_when_the_draft_moves(core: MagicMock) -> None:
    light = _light(core, MATRIX)
    light.replace_config(
        replace_model(light.config, rows=2, rotate=1, max_brightness=0.5)
    )
    shape = shape_of(light)
    assert shape.rows != light.config.rows

    draft = await core.drafts.create(_solid("#ff0000"), duration_s=60, shape=STRIP)
    frames = _watch(core, draft)
    await _until_drawn(frames, _all_of(1, 10, RED))

    await core.drafts.change(draft.id, virtual_id=MATRIX)
    assert draft.frames is None
    assert draft.effect.status.shape == shape
    columns = shape.pixel_count // shape.rows
    # As it hangs on the wall, and not dimmed as the light is.
    on_the_wall = _all_of(shape.rows, columns, RED)

    def is_drawn_there() -> bool:
        _next_color(light)
        return on_the_wall in frames

    await _until(is_drawn_there)

    await core.drafts.change(draft.id, virtual_id=None)
    assert draft.effect.status.shape == STRIP
    await _until_drawn(frames, _all_of(1, 10, RED))


async def test_it_keeps_the_shape_of_the_light_that_it_lost(core: MagicMock) -> None:
    draft = await _start(core)
    frames = _watch(core, draft)
    shape = shape_of(_light(core))
    assert draft.effect.status.shape == shape
    core.virtuals.set_effect(BIRD, "rainbow", None)
    assert draft.light_lost is LightLost.EFFECT
    assert draft.effect.status.shape == shape
    await _until_drawn(frames, _all_of(1, shape.pixel_count, RED))


async def test_a_shape_for_later_changes_nothing_on_the_light(core: MagicMock) -> None:
    draft = await _start(core)
    _notices(core, draft)
    await core.drafts.change(draft.id, shape=STRIP)
    assert draft.effect.status.shape == shape_of(_light(core))
    assert _notices(core, draft) == []
    await core.drafts.change(draft.id, virtual_id=None)
    assert draft.effect.status.shape == STRIP


async def test_without_a_light_or_a_shape_it_is_not_drawn(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = await _start(core, virtual_id=None)
    _refuse(monkeypatch, TooHeavy("a"))
    await core.drafts.change(draft.id, description=_solid("#0000ff"))
    assert draft.frames is None
    assert draft.effect.status.shape is None
    assert not draft.effect.is_active


@pytest.mark.parametrize(
    ("definition", "loc"),
    [
        ({}, ("body", "shape")),
        (
            {"description": _solid("#0000ff")},
            ("body", "definition", "nodes", 0),
        ),
    ],
)
async def test_a_shape_that_takes_too_long_changes_nothing(
    core: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    definition: DraftChanges,
    loc: tuple[str | int, ...],
) -> None:
    draft = await core.drafts.create(_solid("#ff0000"), duration_s=60, shape=STRIP)
    end = draft.end_timer
    monkeypatch.setattr(drafts, "try_out", MagicMock(side_effect=TooHeavy("a")))
    with pytest.raises(Invalid) as refused:
        await core.drafts.change(
            draft.id, **definition, shape=Shape(pixel_count=1_000_000, rows=1000)
        )
    assert refused.value.loc == loc
    assert key_of(refused.value.told) == TOO_SLOW_AT_THIS_SIZE
    assert draft.end_timer is end
    assert draft.effect.status.shape == STRIP
    await _until_drawn(_watch(core, draft), _all_of(1, 10, RED))
    with pytest.raises(Invalid):
        await core.drafts.create(_solid("#ff0000"), duration_s=60, shape=STRIP)


async def test_one_that_failed_is_drawn_at_once_in_another_shape(
    core: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    draft = await core.drafts.create(_solid("#ff0000"), duration_s=60, shape=STRIP)
    _break(monkeypatch, draft.effect.running)
    frames = _watch(core, draft)
    await _until_drawn(frames, _all_of(1, 10, BLACK))
    await core.drafts.change(draft.id, shape=Shape(pixel_count=4, rows=2))
    await _until_drawn(frames, _all_of(2, 2, RED))


async def test_the_end_of_a_draft_on_no_light(core: MagicMock) -> None:
    draft = await core.drafts.create(_solid("#ff0000"), duration_s=60, shape=STRIP)
    frames = _watch(core, draft)
    await _until(lambda: bool(frames))
    drawn = draft.frames
    core.drafts.end(draft.id)
    assert not core.drawing.is_drawn(drawn)
    assert not core.preview_sampler.wants_draft(draft.id)
    assert not draft.effect.is_active
    with pytest.raises(NotFound):
        core.drafts.draw_for_previews(draft.id)


async def test_a_light_that_is_switched_off_leaves_the_draft_on_the_screen(
    core: MagicMock,
) -> None:
    core.virtuals.set_effect(BIRD, "rainbow", None)
    core.virtuals.set_active(BIRD, False)
    draft = await core.drafts.create(
        _solid("#ff0000"), duration_s=60, virtual_id=BIRD, shape=STRIP
    )
    assert draft.light_lost is LightLost.OFF
    await _until_drawn(_watch(core, draft), _all_of(1, 10, RED))


def _draw_with(
    monkeypatch: pytest.MonkeyPatch, version: Version, on: Callable[[Grid], Program]
) -> None:
    monkeypatch.setattr(version, "on", MagicMock(side_effect=on))


def _refuse_on(monkeypatch: pytest.MonkeyPatch, shape: Shape) -> None:
    """Every try-out in this shape from now on takes too long."""

    def try_out(_version: Version, grid: Grid, *_others: object) -> Pace:
        if (grid.rows, grid.columns) == (shape.rows, shape.pixel_count // shape.rows):
            raise TooHeavy("a")
        return Pace.FULL

    monkeypatch.setattr(drafts, "try_out", try_out)


async def test_a_shape_is_tried_while_the_draft_is_on_a_light(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = await _start(core)
    _refuse_on(monkeypatch, STRIP)
    blue = _solid("#0000ff")
    for sent in (
        core.drafts.change(draft.id, shape=STRIP),
        core.drafts.change(draft.id, description=blue, shape=STRIP, name="Blue"),
        core.drafts.create(blue, duration_s=60, virtual_id=MATRIX, shape=STRIP),
    ):
        with pytest.raises(Invalid) as refused:
            await sent
        assert refused.value.loc == ("body", "shape")
        assert key_of(refused.value.told) == TOO_SLOW_AT_THIS_SIZE
    assert core.drafts.all() == [draft]
    assert (draft.revision, draft.name, draft.own_shape) == (1, None, None)
    assert _next_color(_light(core)) == RED
    assert not _light(core, MATRIX).runs


async def test_a_definition_that_only_its_light_can_draw(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The light shows it. Without the light it isn't drawn, until one that fits."""
    draft = await _start(core)
    await core.drafts.change(draft.id, shape=STRIP)
    _refuse_on(monkeypatch, STRIP)
    await core.drafts.change(draft.id, description=_solid("#0000ff"))
    assert _next_color(_light(core)) == BLUE

    await core.drafts.change(draft.id, virtual_id=None)
    frames = _watch(core, draft)
    assert (draft.frames, draft.shape) == (None, STRIP)
    assert key_of(draft.screen_problem) == TOO_SLOW_AT_THIS_SIZE
    await core.drafts.change(draft.id)  # only renews it
    assert draft.frames is None
    with pytest.raises(Invalid):
        await core.drafts.change(draft.id, description=_solid("#00ff00"))

    monkeypatch.undo()
    await core.drafts.change(draft.id, description=_solid("#00ff00"))
    assert draft.screen_problem is None
    await _until_drawn(frames, _all_of(1, 10, GREEN))


async def test_one_that_gets_too_slow_on_no_light_stops(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = await _start(core)
    await core.drafts.change(draft.id, virtual_id=None)
    _notices(core, draft)
    with monkeypatch.context() as slow:
        slow.setattr(BuiltEffect, "too_slow", True)
        frames = _watch(core, draft)
        await _until(lambda: draft.frames is None)
    assert key_of(draft.screen_problem) == TOO_SLOW_AT_THIS_SIZE
    assert not draft.effect.is_active
    assert _notices(core, draft)[-1] == "changed"

    # The shape that it has can be sent again too.
    assert draft.shape is not None
    await core.drafts.change(draft.id, shape=draft.shape)
    await _until_drawn(frames, _all_of(1, draft.shape.pixel_count, RED))


async def _drawn_with_long_frames(
    core: MagicMock, are_long: Callable[[int], bool], monkeypatch: pytest.MonkeyPatch
) -> tuple[Draft, list[Grid]]:
    """A draft that somebody watches, and what its frames are drawn on: number n says
    that it worked for a long time if are_long(n). On a busy computer, frames that really
    work so long are also too slow for the pace of the effect, and that stops it too."""
    draft = await core.drafts.create(_solid("#ff0000"), duration_s=60, shape=STRIP)
    version, on = draft.effect.running, draft.effect.running.on
    asked: list[Grid] = []
    worked_s = 0

    def works(grid: Grid) -> Program:
        nonlocal worked_s
        asked.append(grid)
        if are_long(len(asked)):
            worked_s += 1
        return on(grid)

    clock = SimpleNamespace(
        perf_counter=time.perf_counter, thread_time=lambda: worked_s
    )
    monkeypatch.setattr(drafts, "time", clock)
    _draw_with(monkeypatch, version, works)
    _watch(core, draft)
    return draft, asked


@pytest.mark.parametrize("pace", [Pace.FULL, Pace.HALF_RATE])
async def test_three_long_frames_in_a_row_stop_it(
    core: MagicMock, pace: Pace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The frames that half the rate leaves out don't count between them."""
    draft, asked = await _drawn_with_long_frames(
        core, lambda number: number > 1, monkeypatch
    )
    draft.effect._pace = PaceKeeper(pace)
    await _until(lambda: draft.frames is None)
    assert key_of(draft.screen_problem) == TOO_SLOW_AT_THIS_SIZE
    assert len(asked) == 4


async def test_a_long_frame_now_and_then_does_not_stop_it(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The computer handed out memory, say: that counts as work of the frame."""
    draft, asked = await _drawn_with_long_frames(
        core, lambda number: number % 3 != 0, monkeypatch
    )
    await _until(lambda: len(asked) >= 9)
    assert draft.frames is not None
    assert draft.screen_problem is None


@pytest.mark.parametrize("what", ["light", "shape", "definition", "color", "end"])
async def test_the_loop_does_not_wait_for_a_frame_that_is_drawn(
    core: MagicMock, what: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    core.palette.colors.create("Sea", "#0000ff")
    [sea] = [c.id for c in core.palette.colors.entries() if c.name == "Sea"]
    draft = await core.drafts.create(_solid(sea), duration_s=60, shape=STRIP)
    old, version = draft.effect, draft.effect.running
    is_drawn, go_on = threading.Event(), threading.Event()
    on = version.on

    def hangs(grid: Grid) -> Program:
        is_drawn.set()
        assert go_on.wait(10)
        return on(grid)

    _draw_with(monkeypatch, version, hangs)
    frames = _watch(core, draft)
    await _until(is_drawn.is_set)
    began = time.perf_counter()
    match what:
        case "light":
            await core.drafts.change(draft.id, virtual_id=BIRD)
            assert _next_color(_light(core)) == BLUE
        case "shape":
            await core.drafts.change(draft.id, shape=Shape(pixel_count=4, rows=2))
        case "definition":
            await core.drafts.change(draft.id, description=_solid("#00ff00"))
        case "color":
            core.palette.colors.update(sea, value="#00ff00")
            core.drafts.redraw_users_of(sea)
        case _:
            core.drafts.end(draft.id)
    assert time.perf_counter() - began < 1
    if what in ("shape", "definition", "color"):
        color = BLUE if what == "shape" else GREEN
        rows, columns = (2, 2) if what == "shape" else (1, 10)
        await _until(lambda: _all_of(rows, columns, color) in frames)
    assert old.is_active
    go_on.set()
    await _until(lambda: not old.is_active)
    assert draft.effect.is_active is (what != "end")


@pytest.mark.parametrize("is_deleted", [True, False])
async def test_nor_does_it_for_a_color_that_only_the_settings_of_a_light_have(
    core: MagicMock, is_deleted: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    sea = core.palette.colors.create("Sea", "#0000ff").id
    core.virtuals.set_effect(BIRD, "rainbow", cfg({"background_color": sea}))
    core.virtuals.set_effect(BIRD, "energy", cfg({}))
    draft = await core.drafts.create(
        _solid("#000000"),
        duration_s=60,
        virtual_id=BIRD,
        as_on_light=EffectOnLight(BIRD, "rainbow"),
    )
    await core.drafts.change(draft.id, virtual_id=None, shape=STRIP)
    old, version = draft.effect, draft.effect.running
    is_drawn, go_on = threading.Event(), threading.Event()
    on = version.on

    def hangs(grid: Grid) -> Program:
        is_drawn.set()
        assert go_on.wait(10)
        return on(grid)

    _draw_with(monkeypatch, version, hangs)
    _watch(core, draft)
    await _until(is_drawn.is_set)
    began = time.perf_counter()
    if is_deleted:
        core.palette.colors.delete(sea)
    else:
        core.palette.colors.update(sea, value="#00ff00")
        core.drafts.redraw_users_of(sea)
    assert time.perf_counter() - began < 1
    now = "#0000ff" if is_deleted else "#00ff00"
    assert draft.effect.config.background_color == now
    go_on.set()
    await _until(lambda: not old.is_active)
    assert draft.effect.is_active


@pytest.mark.parametrize(("fps", "drawn"), [(2, 10), (30, 30), (120, 60)])
async def test_its_time_for_a_frame_is_that_of_the_rate_it_is_drawn_at(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch, fps: int, drawn: int
) -> None:
    draft = await core.drafts.create(_solid("#ff0000"), duration_s=60, shape=STRIP)
    rates: list[int] = []
    render = draft.effect.render

    def rendered() -> None:
        assert draft.effect._virtual is not None
        rates.append(draft.effect._virtual.refresh_rate)
        render()

    monkeypatch.setattr(draft.effect, "render", rendered)
    _watch(core, draft, fps)
    await _until(lambda: len(rates) > 1)
    assert set(rates) == {drawn}


async def test_its_time_is_right_in_a_slow_preview(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each frame is drawn just when the one before asked for it."""
    draft = await core.drafts.create(_solid("#ff0000"), duration_s=60, shape=STRIP)
    _watch(core, draft, fps=1)
    assert draft.frames is not None
    assert core.drawing.remove(draft.frames, timeout=5)  # here the test draws
    clock = HandClock()
    monkeypatch.setattr(timeit, "default_timer", clock)
    draft.frames.draw()
    began, before = clock.now, draft.effect._memory.seconds
    for _ in range(4):
        wait = draft.frames.draw()
        assert wait is not None
        clock.now += wait
    draft.frames.draw()
    passed = draft.effect._memory.seconds - before
    assert passed == pytest.approx(clock.now - began)


async def test_a_definition_refused_on_no_light_does_not_name_one(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = await core.drafts.create(_solid("#ff0000"), duration_s=60, shape=STRIP)
    _refuse(monkeypatch, TooHeavy("a"))
    with pytest.raises(Invalid) as refused:
        await core.drafts.change(draft.id, description=_solid("#0000ff"))
    assert key_of(refused.value.told) == TOO_SLOW_AT_THIS_SIZE
    assert refused.value.loc == ("body", "definition", "nodes", 0)


async def test_its_shape_follows_the_rows_of_its_light(core: MagicMock) -> None:
    draft = await _start(core, virtual_id=MATRIX)
    light = _light(core, MATRIX)
    pixels = light.effective_pixel_count
    frames = _watch(core, draft)
    light.replace_config(replace_model(light.config, rows=2))
    _notices(core, draft)
    _next_color(light)
    await _until(lambda: _all_of(2, pixels // 2, RED) in frames)
    assert draft.shape == Shape(pixel_count=pixels // 2 * 2, rows=2)
    assert _notices(core, draft) == ["changed"]
    core.virtuals.set_effect(MATRIX, "rainbow", None)
    await _until_drawn(frames, _all_of(2, pixels // 2, RED))


async def test_a_save_that_fails_once_the_light_is_gone_leaves_it_on_the_screen(
    core: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = await _start(core)
    frames = _watch(core, draft)
    light = _light(core)

    def set_effect(*_arguments: object, **_options: object) -> None:
        core.virtuals._take_draft_from(light, LightLost.EFFECT)
        raise Conflict("it can't start")

    monkeypatch.setattr(core.virtuals, "set_effect", set_effect)
    with pytest.raises(Conflict):
        core.drafts.save(draft.id, name="Mine")
    assert core.drafts.all() == [draft]
    assert (draft.virtual_id, draft.light_lost) == (None, LightLost.EFFECT)
    count = light.effective_pixel_count
    await _until_drawn(frames, _all_of(1, count, RED))


# ---- with the settings of the light --------------------------------------------

_OF_THE_LIGHT = {
    "brightness": 0.5,
    "flip": True,
    "mirror": True,
    "blur": 2.0,
    "background_color": "#000040",
    "background_brightness": 0.5,
}
_PARTS = {
    "mask": EffectPart(type="single_color", config={"color": "#ffffff"}),
    "foreground": EffectPart(
        type="single_color", config={"color": "#ff0000", "background_color": "#ff8000"}
    ),
    "background": EffectPart(type="single_color"),
}


def _blender_as_layers(core: MagicMock) -> Description:
    """As the page makes them of _PARTS."""
    nodes: list[dict[str, object]] = [
        {"id": name, "type": "effect", "params": {"effect": part.model_dump()}}
        for name, part in _PARTS.items()
    ]
    above = {"image": "foreground", "below": "under", "mask": "mask"}
    nodes += [
        {"id": "under", "type": "layer", "inputs": {"image": "background"}},
        {"id": "over", "type": "layer", "inputs": above},
    ]
    return read_description(
        {"version": 1, "nodes": nodes, "output": "over"}, core.effects.settings_of_layer
    )


def _picture(virtual: Virtual) -> list[list[float]]:
    """Once each of its effects has taken a step, which they do at their own pace."""
    effect = virtual.draft or virtual.active_effect
    assert effect is not None
    inside = effect.whole_effects if isinstance(effect, BuiltEffect) else effect.parts
    for one in inside.values():
        if isinstance(one, TemporalEffect):
            one.step()
    virtual.assembled_frame = None
    draw_frame(virtual)
    assert virtual.assembled_frame is not None
    return np.round(virtual.assembled_frame).tolist()


async def test_a_blender_looks_the_same_as_a_draft_and_once_that_is_saved(
    core: MagicMock,
) -> None:
    """Its colors add up to more than a light has, so it has to be dimmed last."""
    core.drawing.stop(1)  # no steps but those that this test takes
    core.virtuals.set_effect(BIRD, "blender", cfg(_OF_THE_LIGHT), parts=_PARTS)
    bird = core.virtuals.get_or_raise(BIRD)
    before = _picture(bird)
    assert np.any(before)
    draft = await core.drafts.create(
        _blender_as_layers(core),
        duration_s=60,
        virtual_id=BIRD,
        as_on_light=EffectOnLight(BIRD, "blender"),
    )
    assert _picture(bird) == before
    change = core.drafts.save(draft.id, name="Layers")
    assert bird.active_effect.type == change.entry.id
    assert _picture(bird) == before
    config = bird.active_effect.stored_config.as_dict()
    assert {name: config[name] for name in _OF_THE_LIGHT} == _OF_THE_LIGHT


async def test_the_settings_of_a_light_stay_with_that_light(core: MagicMock) -> None:
    red = _solid("#ff0000")
    dimmed = [127.5, 0.0, 0.0]
    core.virtuals.set_effect(BIRD, "rainbow", cfg({"brightness": 0.5}))
    bird, matrix = (core.virtuals.get_or_raise(light) for light in (BIRD, MATRIX))
    draft = await core.drafts.create(
        red, duration_s=60, virtual_id=BIRD, as_on_light=EffectOnLight(BIRD, "rainbow")
    )
    assert _next_color(bird) == dimmed
    await core.drafts.change(draft.id, virtual_id=MATRIX)
    assert _next_color(matrix) == RED
    await core.drafts.change(draft.id, virtual_id=BIRD)
    assert _next_color(bird) == dimmed
    await core.drafts.change(draft.id, virtual_id=MATRIX)
    core.drafts.save(draft.id, name="Red")
    assert matrix.active_effect.stored_config.as_dict()["brightness"] == 1

    # Also of one that gets to its light later.
    later = await core.drafts.create(
        red, duration_s=60, shape=STRIP, as_on_light=EffectOnLight(BIRD, "rainbow")
    )
    await core.drafts.change(later.id, virtual_id=BIRD)
    assert _next_color(bird) == dimmed


@pytest.mark.parametrize("shown_on", [None, MATRIX])
async def test_a_light_remembers_them_for_an_effect_that_is_saved_elsewhere(
    core: MagicMock, shown_on: VirtualId | None
) -> None:
    core.virtuals.set_effect(BIRD, "rainbow", cfg({"brightness": 0.5}))
    bird = _light(core)
    like = EffectOnLight(BIRD, "rainbow")
    draft = await core.drafts.create(
        _solid("#ff0000"), duration_s=60, virtual_id=BIRD, as_on_light=like
    )
    await core.drafts.change(draft.id, virtual_id=shown_on)
    saved = core.drafts.save(draft.id, name="Red").entry.id
    assert core.virtuals.running_effect(BIRD)[0] == "rainbow"  # it goes on
    core.virtuals.set_effect(BIRD, saved, None)
    assert _next_color(bird) == [127.5, 0.0, 0.0]


@pytest.mark.parametrize("is_deleted", [True, False])
async def test_a_color_of_the_light_that_changes_in_the_palette(
    core: MagicMock, is_deleted: bool
) -> None:
    color = core.palette.colors.create("Mine", "#00ff00")
    background = cfg({"background_color": color.id})
    core.virtuals.set_effect(BIRD, "rainbow", background)
    core.virtuals.set_effect(BIRD, "energy", cfg({}))
    like = EffectOnLight(BIRD, "rainbow")
    draft = await core.drafts.create(
        _solid("#000000"), duration_s=60, virtual_id=BIRD, as_on_light=like
    )
    bird = _light(core)
    green, blue = [0.0, 255.0, 0.0], [0.0, 0.0, 255.0]
    assert _next_color(bird) == green
    if is_deleted:
        core.palette.colors.delete(color.id)
    else:
        core.palette.colors.update(color.id, value="#0000ff")
    now = green if is_deleted else blue
    assert _next_color(bird) == now
    await core.drafts.change(draft.id, virtual_id=MATRIX)
    await core.drafts.change(draft.id, virtual_id=BIRD)
    assert _next_color(bird) == now
    core.drafts.save(draft.id, name="Mine")
    assert _next_color(bird) == now


async def test_a_light_that_is_gone_has_no_settings_to_take(core: MagicMock) -> None:
    draft = await core.drafts.create(
        _solid("#ff0000"),
        duration_s=60,
        virtual_id=BIRD,
        as_on_light=EffectOnLight(VirtualId("gone"), "rainbow"),
    )
    assert draft.settings_on(BIRD) == {}
    assert _next_color(_light(core)) == RED


@pytest.mark.parametrize("is_replaced", [True, False])
async def test_a_light_remembers_them_when_that_effect_is_gone(
    core: MagicMock, is_replaced: bool
) -> None:
    bird = _light(core)
    bird.replace_config(replace_model(bird.config, transition_time=5))
    core.virtuals.set_effect(BIRD, "rainbow", cfg({"brightness": 0.5}))
    if is_replaced:
        core.virtuals.set_effect(BIRD, "energy", cfg({"brightness": 0.9}))
    else:
        core.virtuals.clear_effect(BIRD)
        assert isinstance(bird.active_effect, DummyEffect)  # the last one fades out
    like = EffectOnLight(BIRD, "rainbow")
    await core.drafts.create(
        _solid("#ff0000"), duration_s=60, virtual_id=BIRD, as_on_light=like
    )
    assert _next_color(bird) == [127.5, 0.0, 0.0]


async def test_a_draft_has_settings_of_its_own_unless_it_is_to_have_the_lights(
    core: MagicMock,
) -> None:
    core.virtuals.set_effect(BIRD, "rainbow", cfg({"brightness": 0.5}))
    await core.drafts.create(_solid("#ff0000"), duration_s=60, virtual_id=BIRD)
    assert _next_color(core.virtuals.get_or_raise(BIRD)) == RED
