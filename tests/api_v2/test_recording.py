"""What is recorded for a support package, also of what is gone at its end."""

import asyncio
import time
from collections.abc import Callable
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from ledfx.api.v2.recording import record_for_a_while
from ledfx.drawing import Draw, Drawing, Drawn
from ledfx.effect_builder.saved_type import new_saved_type
from ledfx.effects.rainbow import RainbowEffect
from ledfx.preview import PreviewClient, PreviewKind, PreviewStream, SentPreview
from ledfx.support_package.cleaning import Plain

SAVED = "eff_0123456789"


def a_light(light_id: str, effect: object, *, sends: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        id=light_id,
        active=True,
        led_count=50,
        refresh_rate=60,
        running_effect=effect,
        sends_frames=sends,
        draft=None,
    )


@pytest.fixture
def ledfx() -> MagicMock:
    rainbow = MagicMock(spec=RainbowEffect, type="rainbow")
    saved = MagicMock(spec=new_saved_type(SAVED), type=SAVED)
    core = MagicMock(drawing=Drawing())
    core.virtuals = {"a": a_light("a", rainbow), "b": a_light("b", saved)}
    core.preview_sampler.clients.return_value = set()
    core.events.count_listeners.return_value = 0
    return core


async def test_what_is_gone_at_the_end_is_in_it_too(ledfx: MagicMock) -> None:
    """A light that is deleted meanwhile, and a source of OBS that goes."""
    source = PreviewClient("a source", is_obs=True)
    stream = PreviewStream(PreviewKind.VIRTUAL, "a", None, 30)

    def begin(on_sent: Callable[[SentPreview], None]) -> Callable[[], None]:
        on_sent(SentPreview(stream, 1, 50, 1, is_event=False, clients=(source,)))
        on_sent(SentPreview(stream, 1, 50, 1, is_event=False))
        return ledfx.virtuals.clear

    ledfx.preview_sampler.record = begin
    recording = await record_for_a_while(ledfx)
    assert ledfx.virtuals == {}
    assert [light.light_id for light in recording.lights] == ["a", "b"]
    assert (recording.pages, recording.obs_sources) == (0, 1)
    assert [preview.frames for preview in recording.previews] == [2]


async def test_a_light_that_shows_a_draft_says_so(ledfx: MagicMock) -> None:
    """Not the effect, which draws nothing meanwhile, unless the draft failed."""
    shows, failed = ledfx.virtuals.values()
    shows.draft = SimpleNamespace(is_dark=False)
    failed.draft = SimpleNamespace(is_dark=True)
    of_shows, of_failed = [
        light.effect for light in (await record_for_a_while(ledfx)).lights
    ]
    assert isinstance(of_shows, Plain)
    assert of_shows != "rainbow"
    assert of_failed == SAVED


async def test_it_says_what_holds_at_the_end(ledfx: MagicMock) -> None:
    """Sending was paused when the last time was measured, and goes on."""

    def measured(_: str, tell: Callable[[object], None]) -> Callable[[], None]:
        tell(SimpleNamespace(draw_s_average=0.002, sends_frames=False))
        return lambda: None

    ledfx.frame_timer.watch = measured
    (light, _) = (await record_for_a_while(ledfx)).lights
    assert (light.sends_frames, light.effect_s) == (True, 0.002)


async def test_a_light_that_begins_meanwhile_says_that_it_sends_nothing(
    ledfx: MagicMock,
) -> None:
    late = {"c": a_light("c", None, sends=False)}
    asyncio.get_running_loop().call_soon(ledfx.virtuals.update, late)
    lights = (await record_for_a_while(ledfx)).lights
    assert [light.sends_frames for light in lights] == [True, True, False]


async def test_a_light_that_was_only_on_for_a_moment_is_in_it_too(
    ledfx: MagicMock,
) -> None:
    """LedFx looks once a second which ones are on."""
    ledfx.drawing = MagicMock()
    for light_id in ("c", "d"):
        ledfx.virtuals[light_id] = a_light(light_id, None)
        ledfx.virtuals[light_id].active = False

    def draw_one_frame() -> None:
        (tell,) = ledfx.drawing.record.call_args.args
        drawn = Drawn("Virtual c", lambda: None, light_id="c")
        tell(Draw(drawn, time.perf_counter(), 0.0, 0.001, 0.001, "Drawing 1"))

    asyncio.get_running_loop().call_soon(draw_one_frame)
    recording = await record_for_a_while(ledfx)
    assert [light.light_id for light in recording.lights] == ["a", "b", "c"]
    assert recording.drawn.lights["c"].frames == 1


async def test_a_draw_that_ends_afterwards_changes_nothing(ledfx: MagicMock) -> None:
    ledfx.drawing = MagicMock()
    recording = await record_for_a_while(ledfx)
    (tell,) = ledfx.drawing.record.call_args.args
    late = Drawn("Virtual c", lambda: None, light_id="c")
    tell(Draw(late, 1.0, 0.0, 0.1, 0.1, "Drawing 1"))
    assert recording.drawn.draws == []


async def test_the_id_of_an_effect_that_somebody_made_is_cleaned(
    ledfx: MagicMock,
) -> None:
    """It is in the settings, and becomes a word such as [Effect 1]."""
    of_ledfx, saved = [
        light.effect for light in (await record_for_a_while(ledfx)).lights
    ]
    assert isinstance(of_ledfx, Plain)
    assert saved == SAVED
    assert not isinstance(saved, Plain)
