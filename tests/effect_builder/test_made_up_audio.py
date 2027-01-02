"""The sound of the made-up song, which the effects of LedFx in a draft hear."""

import ast
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest

import ledfx.effects
from ledfx.effect_builder.made_up_audio import MadeUpAudio
from ledfx.effect_builder.made_up_sound import made_up_sound
from ledfx.effects.audio import AudioAnalysisSource, AudioInputSource
from tests.test_utilities.virtuals_core import running_core

START = 1000.0  # a bar begins
BLOCK_S = 1 / 60


@pytest.fixture
def core(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


@pytest.fixture
def audio(core: MagicMock) -> MadeUpAudio:
    return MadeUpAudio(core)


def _play(audio: MadeUpAudio, seconds: float, start: float = START) -> Iterator[float]:
    """Each block of so many seconds, and when it ends."""
    for number in range(round(seconds * 60)):
        # A bit later, as a frame is: it is in no block that has not ended.
        ends_at = start + number * BLOCK_S
        audio.play_until(ends_at + BLOCK_S / 2)
        yield ends_at


def test_it_is_where_the_signals_are(audio: MadeUpAudio) -> None:
    for now in _play(audio, 3):
        expected = made_up_sound(now + 1e-6).levels
        assert audio.bar_oscillator() / 4 == pytest.approx(expected["bar"], abs=1e-3)
        assert audio.has_beat()
    assert audio.tempo_bpm() == 120


def test_each_beat_comes_once(audio: MadeUpAudio) -> None:
    beats = [now for now in _play(audio, 4) if audio.bpm_beat_now()]
    # Where it starts, nobody was there for the beat before.
    assert beats[-7:] == pytest.approx([START + half / 2 for half in range(1, 8)])


def _names_that_effects_read() -> set[str]:
    """Of the sound, which they call data, audio or self.audio."""
    names = set()
    for path in Path(ledfx.effects.__path__[0]).glob("*.py"):
        if path.stem in ("audio", "melbank"):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Attribute):
                of = node.value
                name = of.attr if isinstance(of, ast.Attribute) else None
                name = of.id if isinstance(of, ast.Name) else name
                if name in ("data", "audio", "_audio"):
                    names.add(node.attr)
    return names


@pytest.fixture
def finds_the_beat(core: MagicMock) -> MadeUpAudio:
    """Hears the same song, and has to find the beat in it as LedFx's source does."""
    base = vars(AudioAnalysisSource)
    knows = [name for name in vars(MadeUpAudio) if name in base and name[:2] != "__"]
    assert "bar_oscillator" in knows
    return type("FindsTheBeat", (MadeUpAudio,), {n: base[n] for n in knows})(core)


def test_what_effects_read_moves_as_in_ledfx_own_analysis(
    audio: MadeUpAudio, finds_the_beat: MadeUpAudio
) -> None:
    """Also what a method sets besides what it returns, such as beat_counter."""
    sources = {"knows": audio, "finds": finds_the_beat}
    seen: dict[str, dict[str, set[str]]] = {name: {} for name in sources}
    names = {name for name in _names_that_effects_read() if hasattr(audio, name)}
    assert {"beat_counter", "lows_power", "sections"} <= names
    for _ in _play(audio, 12):
        finds_the_beat.play_until(audio._next / 60 - BLOCK_S / 2)
        for which, source in sources.items():
            for name in names:
                value = getattr(source, name)
                try:
                    value = value() if callable(value) else value
                except TypeError:
                    continue  # it wants to know which part of the sound
                seen[which].setdefault(name, set()).add(repr(value))
    moves = {
        which: {name for name, values in of.items() if len(values) > 1}
        for which, of in seen.items()
    }
    assert moves["knows"] >= moves["finds"] - {"tempo_bpm", "tempo_confidence"}


def test_the_song_parts_are_those_of_ledfx_own_analysis(
    audio: MadeUpAudio, finds_the_beat: MadeUpAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    """They need a beat tracker, also where the beat is known."""
    # Both of them get one when they are first read, and not one that heard more.
    monkeypatch.setattr(finds_the_beat, "_tempo_suits_sections", lambda: False)
    for now in _play(audio, 40):
        finds_the_beat.play_until(now + BLOCK_S / 2)
        assert audio.sections() == finds_the_beat.sections(), now - START


def test_the_analysis_hears_the_drums(audio: MadeUpAudio) -> None:
    drums = {"kick": audio.kick_now, "snare": audio.snare_now}
    heard: dict[str, list[float]] = {name: [] for name in drums}
    for now in _play(audio, 6):
        for name, hears in drums.items():
            if hears():
                heard[name].append(now)
    # After a second, as a detector has to hear some of it first. A kick for each
    # beat, and at least one for every second beat of the snare.
    for name, every in (("kick", 0.5), ("snare", 1.0)):
        slots = {int((now - START) / every) for now in heard[name] if now > START + 1}
        assert len(slots) >= 4.5 / every, name


def test_the_bass_comes_with_the_kick_and_goes(audio: MadeUpAudio) -> None:
    after: dict[int, list[float]] = {}
    for now in _play(audio, 8):
        power = audio.bass_power(filtered=False)
        if now > START + 4:
            after.setdefault(round((now - START) * 60) % 30, []).append(power)
    means = [float(np.mean(after[block])) for block in range(30)]
    assert max(means[:6]) > 3 * min(means)


def test_it_never_counts_as_silence(audio: MadeUpAudio) -> None:
    assert all(audio.is_loud() for now in _play(audio, 4) if now > START + 0.1)


def test_after_a_break_it_plays_only_the_end_of_it(audio: MadeUpAudio) -> None:
    audio.play_until(START)
    before = audio.block_number
    audio.play_until(START + 3600)
    assert 1 <= audio.block_number - before <= 20
    audio.play_until(START + 3600)
    audio.play_until(START + 3600 + BLOCK_S)
    assert audio.block_number - before <= 21


def test_only_its_subscribers_hear_it(
    core: MagicMock, audio: MadeUpAudio, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not the page's picture of the sound, nor what waits for silence."""
    monkeypatch.setattr(AudioInputSource, "_audio_stream_active", True)
    for name in ("signals", "song_parts", "spectrum", "silence_scene"):
        monkeypatch.setattr(core, name, MagicMock())
    heard = MagicMock()
    assert audio.subscribe(heard) is audio
    audio.play_until(START)
    calls = heard.call_count
    assert calls == audio.block_number > 0
    audio.unsubscribe(heard)
    audio.play_until(START + 1)
    assert heard.call_count == calls
    for name in ("signals", "song_parts", "spectrum", "silence_scene"):
        assert not getattr(core, name).mock_calls, name


def test_a_block_of_one_source_is_none_for_another(core: MagicMock) -> None:
    one, other = MadeUpAudio(core), MadeUpAudio(core)
    one.play_until(START)
    heard = MagicMock(wraps=one._onset)
    one._onset = heard
    other.play_until(START + 1)
    one.onset()
    assert not heard.called
    one.play_until(START + BLOCK_S)
    assert heard.call_count == 1


def test_a_result_of_a_block_can_be_read_by_way_of_the_class(
    audio: MadeUpAudio,
) -> None:
    """As effects that choose what to follow may do; the detector hears it once."""
    audio.play_until(START)
    heard = MagicMock(wraps=audio._onset)
    audio._onset = heard
    audio.play_until(START + BLOCK_S)
    assert AudioAnalysisSource.onset(audio) == audio.onset()
    assert heard.call_count == 1


def test_it_changes_no_setting(core: MagicMock) -> None:
    before = core.config.model_dump()
    MadeUpAudio(core).play_until(START)
    after = core.config.model_dump()
    # LedFx's own source stores the melbanks that it made of the settings. This does
    # the same.
    assert {**after, "melbank_collection": None} == {
        **before,
        "melbank_collection": None,
    }
