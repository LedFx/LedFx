"""The computer's clock can be set back, by its user or by a time server. What LedFx
times goes on as if nothing had happened."""

from collections.abc import Iterator

import numpy as np
import pytest

from ledfx.effects.frontend import FrontendEffect
from ledfx.effects.melt_and_sparkle import MeltSparkle
from ledfx.effects.real_strobe import Strobe
from ledfx.events import FrontendVisualiserDataEvent
from tests.test_hits_after_a_pause import hear, strobing
from tests.test_tempo_hint_phase import _run, _source, _use
from tests.test_utilities.fake_ledfx import fake_ledfx

AN_HOUR = 3600.0


class Clocks:
    """The clock on the wall, and the one that nobody can set."""

    def __init__(self) -> None:
        self.wall = 1_700_000_000.0
        self.running = 500.0

    def go_on(self, seconds: float) -> None:
        self.wall += seconds
        self.running += seconds


@pytest.fixture
def clocks(monkeypatch: pytest.MonkeyPatch) -> Iterator[Clocks]:
    clocks = Clocks()
    with monkeypatch.context() as patched:
        patched.setattr("time.time", lambda: clocks.wall)
        patched.setattr("time.monotonic", lambda: clocks.running)
        patched.setattr("timeit.default_timer", lambda: clocks.running)
        yield clocks


@pytest.mark.parametrize("effect_type", [Strobe, MeltSparkle])
def test_the_strobes_go_on(
    effect_type: type[Strobe | MeltSparkle],
    clocks: Clocks,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effect = strobing(effect_type, monkeypatch)
    effect.strobe_wait_time = 0.1
    hear(effect, clocks.running, hit=True)
    assert len(effect.hits) == 1

    clocks.wall -= AN_HOUR
    clocks.go_on(0.05)
    hear(effect, clocks.running, hit=True)
    assert len(effect.hits) == 1  # too soon after the last

    clocks.go_on(0.1)
    hear(effect, clocks.running, hit=True)
    assert len(effect.hits) == 2


def test_the_beat_oscillator_goes_on(
    clocks: Clocks, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use(monkeypatch)
    source = _source()
    source.beat_period = 0.5
    source.beat_timestamp = clocks.running

    clocks.wall -= AN_HOUR + 0.2
    clocks.go_on(0.25)

    assert _run(source, 1) == [pytest.approx(0.5)]


def test_a_reloaded_page_can_draw(clocks: Clocks) -> None:
    """The Frontend effect takes the pictures of one page. When that one has sent
    nothing for a while, it takes those of the next."""
    effect = FrontendEffect(fake_ledfx(), {})

    def takes_pictures_of(page: str) -> bool:
        pixels = np.zeros((4, 4, 3), dtype=np.uint8)
        effect._handle_visualiser_data(
            FrontendVisualiserDataEvent("vis", pixels, (4, 4), page)
        )
        return effect._incoming_pixels is pixels

    assert takes_pictures_of("the page")
    assert not takes_pictures_of("the page after a reload")

    clocks.wall -= AN_HOUR
    clocks.go_on(4)

    assert takes_pictures_of("the page after a reload")
