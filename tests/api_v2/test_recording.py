"""What is recorded for a support package, also of what is gone at its end."""

from collections.abc import Callable
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from ledfx.api.v2.recording import record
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
    recording = await record(ledfx)
    assert ledfx.virtuals == {}
    assert [light.light_id for light in recording.lights] == ["a", "b"]
    assert (recording.pages, recording.obs_sources) == (0, 1)
    assert [preview.frames for preview in recording.previews] == [2]


async def test_a_light_that_shows_a_draft_says_so(ledfx: MagicMock) -> None:
    """Not the effect, which draws nothing meanwhile, unless the draft failed."""
    shows, failed = ledfx.virtuals.values()
    shows.draft = SimpleNamespace(is_dark=False)
    failed.draft = SimpleNamespace(is_dark=True)
    of_shows, of_failed = [light.effect for light in (await record(ledfx)).lights]
    assert isinstance(of_shows, Plain)
    assert of_shows != "rainbow"
    assert of_failed == SAVED


async def test_it_says_what_holds_at_the_end(ledfx: MagicMock) -> None:
    """Sending was paused when the last time was measured, and goes on."""

    def measured(_: str, tell: Callable[[object], None]) -> Callable[[], None]:
        tell(SimpleNamespace(draw_s_average=0.002, sends_frames=False))
        return lambda: None

    ledfx.frame_timer.watch = measured
    (light, _) = (await record(ledfx)).lights
    assert (light.sends_frames, light.effect_s) == (True, 0.002)


async def test_a_light_that_begins_meanwhile_says_that_it_sends_nothing(
    ledfx: MagicMock,
) -> None:
    def begin(_: object) -> Callable[[], None]:
        late = a_light("c", None, sends=False)
        return lambda: ledfx.virtuals.update(c=late)

    ledfx.preview_sampler.record = begin
    lights = (await record(ledfx)).lights
    assert [light.sends_frames for light in lights] == [True, True, False]


async def test_a_draw_that_ends_afterwards_changes_nothing(ledfx: MagicMock) -> None:
    ledfx.drawing = MagicMock()
    recording = await record(ledfx)
    (tell,) = ledfx.drawing.record.call_args.args
    late = Drawn("Virtual c", lambda: None, light_id="c")
    tell(Draw(late, 1.0, 0.0, 0.1, 0.1, "Drawing 1"))
    assert recording.draws == []


async def test_the_id_of_an_effect_that_somebody_made_is_cleaned(
    ledfx: MagicMock,
) -> None:
    """It is in the settings, and becomes a word such as [Effect 1]."""
    of_ledfx, saved = [light.effect for light in (await record(ledfx)).lights]
    assert isinstance(of_ledfx, Plain)
    assert saved == SAVED
    assert not isinstance(saved, Plain)
