"""Melbanks, band powers, pitch and volume beat are computed only on demand."""

from collections.abc import Callable, Iterator
from types import SimpleNamespace
from unittest.mock import MagicMock

import aubio
import numpy as np
import pytest

from ledfx.configuration.models import AudioConfig, MelbanksConfig
from ledfx.effects.audio import AudioAnalysisSource, AudioReactiveEffect
from ledfx.effects.demand import READ_WITHIN_BLOCKS, Demand
from ledfx.effects.math import ExpFilter
from ledfx.effects.melbank import FFT_SIZE, MIC_RATE
from ledfx.events import Event, Events, GraphUpdateEvent
from ledfx.spectrum import Spectrum
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_loop import FakeLoop

HOP = MIC_RATE // 60


class Player:
    """An AudioAnalysisSource that runs its analysis, in LedFx's order, on
    the blocks a test plays. No audio stream."""

    def __init__(self) -> None:
        self.source = AudioAnalysisSource.__new__(AudioAnalysisSource)
        self.source._ledfx = fake_ledfx({})
        self.source._ledfx.dev_enabled.return_value = False
        self.loop = FakeLoop()
        self.events = Events(SimpleNamespace(loop=self.loop))
        self.source._ledfx.events = self.events
        self.source._ledfx.spectrum = Spectrum(self.source._ledfx)
        self.source._config = AudioConfig(min_volume=0.2)
        self.source.initialise_analysis()
        self.level = 1.0
        self._vocoder = aubio.pvoc(FFT_SIZE, HOP)

    def volume(self, filtered: bool = True) -> float:
        return self.level

    def play(self, block: np.ndarray, level: float = 1.0) -> None:
        source = self.source
        self.level = level
        source._raw_audio_sample = block
        source._frequency_domain = self._vocoder(block)
        source._invalidate_caches()
        source._update_melbanks()
        source._pitch_tick()
        source._volume_beat_tick()
        source.freq_power()

    def play_noise(
        self, blocks: int, loudness: float = 0.1, level: float = 1.0
    ) -> None:
        rng = np.random.default_rng(blocks)
        for _ in range(blocks):
            noise = loudness * rng.standard_normal(HOP)
            self.play(noise.astype(np.float32), level)


@pytest.fixture
def player(monkeypatch: pytest.MonkeyPatch) -> Iterator[Player]:
    player = Player()
    monkeypatch.setattr(player.source, "volume", player.volume)
    monkeypatch.setattr(player.source, "_audio_stream_active", True, raising=False)
    yield player
    player.source._invalidate_caches()


def blocks_computed(player: Player) -> list[int]:
    """Of the next 8 blocks, how many each melbank is computed for."""
    banks = player.source.melbanks.melbanks
    computed = [0 for _ in banks]
    for _ in range(8):
        for bank in banks:
            bank[:] = -1
        player.play_noise(1)
        for index, bank in enumerate(banks):
            computed[index] += not (bank == -1).all()
    return computed


def test_a_step_is_wanted_until_its_last_read_is_too_long_ago() -> None:
    demand = Demand()
    assert not demand.next_block()

    assert demand.read()
    assert all(demand.next_block() for _ in range(READ_WITHIN_BLOCKS))
    assert not demand.read()

    assert all(demand.next_block() for _ in range(READ_WITHIN_BLOCKS))
    assert not demand.next_block()
    assert demand.read()


def test_a_melbank_nobody_reads_is_computed_for_every_fourth_block(
    player: Player,
) -> None:
    assert blocks_computed(player) == [2, 2, 2]

    player.source.melbanks.want(1)

    assert blocks_computed(player) == [2, 8, 2]
    player.play_noise(READ_WITHIN_BLOCKS)
    assert blocks_computed(player) == [2, 2, 2]


def test_quiet_blocks_do_not_use_up_the_demand(player: Player) -> None:
    """Below min_volume every melbank is zeroed and none is computed."""
    player.play_noise(1)
    player.source.melbanks.want(1)

    player.play_noise(2 * READ_WITHIN_BLOCKS, level=0.0)

    assert blocks_computed(player)[1] == 8


def test_an_effect_reading_its_melbank_keeps_it_computed(
    player: Player, monkeypatch: pytest.MonkeyPatch
) -> None:
    effect = AudioReactiveEffect.__new__(AudioReactiveEffect)
    effect.audio = player.source
    virtual = SimpleNamespace(frequency_range=SimpleNamespace(min=20, max=1500))
    monkeypatch.setattr(effect, "_virtual", virtual, raising=False)
    player.play_noise(1)

    first = effect.melbank(filtered=False)

    # This block's, not the zeros of a melbank not computed yet.
    assert first.max() > 0
    assert blocks_computed(player) == [2, 8, 2]
    AudioReactiveEffect.melbank.cache_clear()


@pytest.mark.parametrize("extra_blocks", [0, 1, 2, 3])
def test_a_melbank_read_after_a_lapse_has_followed_the_music(
    player: Player, monkeypatch: pytest.MonkeyPatch, extra_blocks: int
) -> None:
    """The music got quieter while nobody read it. Its gain has followed, as
    that of a melbank read on every block: it is not near 0."""
    always_read = Player()
    monkeypatch.setattr(always_read.source, "volume", always_read.volume)
    monkeypatch.setattr(always_read.source.melbanks, "UNREAD_INTERVAL", 1)
    for listener in (player, always_read):
        listener.play_noise(60, loudness=0.5)
        listener.play_noise(600 + extra_blocks, loudness=0.1)
        listener.source.melbanks.want(2)

    read = player.source.melbanks
    expected = always_read.source.melbanks
    assert expected.melbanks[2].mean() > 0.3
    np.testing.assert_allclose(read.melbanks[2], expected.melbanks[2], rtol=0.2)


def test_changed_settings_reach_a_reader_in_the_same_block(player: Player) -> None:
    """The new melbanks have had no reader yet."""
    source = player.source
    player.play_noise(1)
    source.lows_power()
    source.volume_beat_now()

    source.change_melbanks(MelbanksConfig(samples=12))
    player.play_noise(1)

    assert len(source.melbanks.melbanks[2]) == 12
    assert source.lows_power(filtered=False) > 0
    assert source.melbanks.melbanks[0].any()
    assert blocks_computed(player) == [8, 2, 8]


@pytest.mark.parametrize("value", [0.2, 3.0])
def test_one_filter_update_can_stand_for_several(value: float) -> None:
    several = ExpFilter(1.0, alpha_decay=0.01, alpha_rise=0.3)
    for _ in range(3):
        several.update(value)
    expected = several.update(value)

    number = ExpFilter(1.0, alpha_decay=0.01, alpha_rise=0.3)
    array = ExpFilter(np.ones(2), alpha_decay=0.01, alpha_rise=0.3)

    assert number.update(value, 4) == pytest.approx(expected)
    assert list(array.update(np.full(2, value), 4)) == pytest.approx([expected] * 2)


@pytest.mark.parametrize("filtered", [True, False])
def test_a_band_power_read_after_a_lapse_is_of_this_block(
    player: Player, filtered: bool
) -> None:
    source = player.source
    player.play_noise(1)
    source.high_power(filtered)
    player.play_noise(READ_WITHIN_BLOCKS + 1)
    assert source.high_power(filtered) > 0
    player.play_noise(READ_WITHIN_BLOCKS + 1)

    # Too quiet to count: every melbank is 0 in this block.
    player.play_noise(1, level=0.0)

    assert source.high_power(filtered) == 0


def test_band_powers_are_computed_only_while_read(player: Player) -> None:
    source = player.source
    player.play_noise(10)
    assert not source.freq_power_raw.any()

    source.lows_power()

    assert source.freq_power_raw.any()
    assert blocks_computed(player) == [2, 2, 8]


def test_pitch_runs_only_while_read(
    player: Player, monkeypatch: pytest.MonkeyPatch
) -> None:
    detector = MagicMock()
    detector.get_pitch.return_value = 60.0
    monkeypatch.setattr(player.source, "_pitch", detector)
    player.play_noise(5)
    detector.assert_not_called()

    assert player.source.pitch() == 60.0
    player.play_noise(5)
    assert detector.call_count == 6

    player.play_noise(2 * READ_WITHIN_BLOCKS)
    assert detector.call_count == 1 + READ_WITHIN_BLOCKS


@pytest.fixture
def beat_band(player: Player) -> Callable[[float], bool]:
    """Plays a block whose beat bands have the given power, and returns
    volume_beat_now(). Beats may follow each other at once."""
    source = player.source
    source.beat_min_time_since = -1.0

    def beat_at(power: float) -> bool:
        def fill(*_: object) -> None:
            source.melbanks.melbanks[0][:] = power

        source.melbanks.melbank_processors[0] = MagicMock(side_effect=fill)
        player.play_noise(1)
        return source.volume_beat_now()

    return beat_at


def test_steady_power_is_no_beat_while_the_history_fills(
    player: Player, beat_band: Callable[[float], bool]
) -> None:
    source = player.source
    assert not any(beat_band(0.5) for _ in range(20))
    player.play_noise(READ_WITHIN_BLOCKS + 1)

    # Steady again after the lapse, at twice the power: the history from
    # before it is dropped.
    assert not any(beat_band(1.0) for _ in range(20))
    assert len(source.beat_power_history) == source.beat_power_history_len


def test_beats_go_on_when_the_clock_is_set_back(
    player: Player,
    beat_band: Callable[[float], bool],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wall = [1_700_000_000.0]
    running = [500.0]
    monkeypatch.setattr("time.time", lambda: wall[0])
    monkeypatch.setattr("timeit.default_timer", lambda: running[0])
    source = player.source
    source.beat_prev_time = running[0]
    source.beat_min_time_since = 0.1

    def beat_after_quiet() -> bool:
        for _ in range(source.beat_power_history_len):
            beat_band(1.0)
        running[0] += 1.0
        wall[0] += 1.0
        return beat_band(2.0)

    assert beat_after_quiet()
    wall[0] -= 3600.0
    assert beat_after_quiet()


def test_a_jump_in_power_is_a_beat_once_the_history_is_full(
    player: Player, beat_band: Callable[[float], bool]
) -> None:
    for _ in range(player.source.beat_power_history_len):
        assert not beat_band(1.0)

    assert beat_band(2.0)


def test_the_graph_keeps_its_melbank_computed(player: Player) -> None:
    graphs: list[GraphUpdateEvent] = []
    player.events.add_listener(
        graphs.append, Event.GRAPH_UPDATE, {"graph_id": "melbank_2"}
    )

    player.play_noise(3)
    player.loop.run_ready()

    # From the first block on, which nothing had asked for before.
    assert len(graphs) == 3
    assert any(graphs[-1].melbank)
    assert blocks_computed(player) == [2, 2, 8]


@pytest.mark.parametrize("slow", [False, True])
def test_all_effects_share_a_lows_clock_that_each_block_moves_on_once(
    player: Player, monkeypatch: pytest.MonkeyPatch, slow: bool
) -> None:
    now = 100.0
    monkeypatch.setattr("ledfx.effects.audio.timeit.default_timer", lambda: now)
    source = player.source
    monkeypatch.setattr(source, "lows_power", lambda filtered=True: 1.0)
    # What an effect calls in each block.
    get_clock = source.slow_lows_clock if slow else source.lows_clock

    clock = get_clock()
    # Longer than a clock runs on by itself without a block.
    blocks = 12
    for _ in range(blocks):
        now += 1 / 60
        player.play_noise(1)
        assert get_clock() is clock
        once = clock.read(now + 1 / 60)
        get_clock()  # another effect, in the same block
        assert clock.read(now + 1 / 60) == once
    heard = sum(1 - 0.9**block for block in range(1, blocks + 1)) if slow else blocks
    assert clock.read(now) == pytest.approx(heard / 60)

    source.initialise_analysis()  # as new audio settings do
    source._invalidate_caches()
    assert get_clock() is clock
