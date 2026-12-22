"""Real Strobe's trigger choices: which audio accessor fires each strobe."""

import json
import typing
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from ledfx.configuration.store import ConfigStore
from ledfx.effects.audio import AudioAnalysisSource
from ledfx.effects.real_strobe import TRIGGER_ACCESSORS, Strobe, Trigger
from tests.test_utilities.fake_ledfx import fake_ledfx

PIXELS = 10


class _Analysis:
    """Every trigger accessor, reporting a hit only for those in `hits`, and
    the accessors read."""

    def __init__(self, *hits: str) -> None:
        self.hits = set(hits)
        self.read: list[str] = []
        self.now = 0.0
        for accessor in TRIGGER_ACCESSORS.values():
            setattr(self, accessor, self._accessor(accessor))

    def block_time(self) -> float:
        return self.now

    def _accessor(self, name: str):
        def read() -> bool:
            self.read.append(name)
            return name in self.hits

        return read


def _strobe(**config: object) -> Strobe:
    effect = Strobe(fake_ledfx(), config)
    effect.pixels = np.zeros((PIXELS, 3))
    effect.on_activate(PIXELS)
    return effect


def _fired(effect: Strobe) -> tuple[bool, bool]:
    """(bass strobe lit, percussive strobe queued)."""
    return bool(effect.bass_strobe_overlay.any()), len(effect.hits) > 0


def test_every_trigger_choice_has_an_accessor() -> None:
    assert set(typing.get_args(Trigger)) == set(TRIGGER_ACCESSORS)
    for accessor in TRIGGER_ACCESSORS.values():
        assert callable(getattr(AudioAnalysisSource, accessor))


def test_new_effects_fire_on_tempo_beats_and_onsets() -> None:
    config = Strobe.Config()
    assert config.bass_strobe_trigger == "tempo beat"
    assert config.strobe_trigger == "onset"
    effect = _strobe()
    assert effect.bass_strobe_trigger == "bpm_beat_now"
    assert effect.strobe_trigger == "onset"


def _saved_strobe(tmp_path: Path, config: dict[str, object]) -> Strobe:
    """The Real Strobe a virtual saved with config by a schema 5 build runs
    after this build loads config.json."""
    virtual: dict[str, object] = {
        "id": "v",
        "config": {"name": "V"},
        "effect": {"type": "real_strobe", "config": config},
    }
    (tmp_path / "config.json").write_text(
        json.dumps({"schema_version": 5, "virtuals": [virtual]})
    )
    entry = ConfigStore.load(str(tmp_path)).data.virtuals[0].effect
    assert entry is not None and entry.type == "real_strobe"
    return _strobe(**entry.config)


def test_an_effect_saved_before_the_triggers_keeps_the_volume_beat(
    tmp_path: Path,
) -> None:
    saved: dict[str, object] = {"bass_strobe_decay_rate": 0.3, "strobe_width": 48}

    effect = _saved_strobe(tmp_path, saved)
    assert effect.config.bass_strobe_trigger == "volume beat"
    effect.audio_data_updated(_Analysis("volume_beat_now"))
    assert _fired(effect) == (True, False)

    effect = _saved_strobe(tmp_path, saved)
    effect.audio_data_updated(_Analysis("bpm_beat_now", "onset"))
    assert _fired(effect) == (False, True)


@pytest.mark.parametrize("stored", ["tempo beat", "kick (filtered)", "volume beat"])
def test_a_saved_trigger_is_kept(tmp_path: Path, stored: str) -> None:
    effect = _saved_strobe(tmp_path, {"bass_strobe_trigger": stored})
    assert effect.config.bass_strobe_trigger == stored


def test_an_effect_the_silence_scene_put_aside_keeps_the_volume_beat(
    tmp_path: Path,
) -> None:
    """LedFx was updated while the silence scene showed: the effect it brings
    back when the sound returns is in its own file, not in config.json."""

    def put_aside(effect_type: str, **config: object) -> dict[str, object]:
        return {"active": True, "effect_type": effect_type, "effect_config": config}

    (tmp_path / "config.json").write_text(json.dumps({"schema_version": 5}))
    recovery = tmp_path / "silence_scene_recovery.json"
    snapshot: dict[str, object] = {
        "version": 1,
        "virtuals": {
            "old": put_aside("real_strobe", strobe_width=48),
            "chosen": put_aside("real_strobe", bass_strobe_trigger="kick"),
            "other": put_aside("single_color"),
        },
    }
    recovery.write_text(json.dumps(snapshot))

    assert ConfigStore.load(str(tmp_path)).error is None

    assert json.loads(recovery.read_text())["virtuals"] == {
        "old": put_aside(
            "real_strobe", strobe_width=48, bass_strobe_trigger="volume beat"
        ),
        "chosen": put_aside("real_strobe", bass_strobe_trigger="kick"),
        "other": put_aside("single_color"),
    }


@pytest.mark.parametrize(("choice", "accessor"), TRIGGER_ACCESSORS.items())
def test_bass_strobe_fires_on_its_trigger_only(choice: str, accessor: str) -> None:
    # The percussive strobe listens to something else, which never fires.
    other = "kick" if choice != "kick" else "snare"
    effect = _strobe(bass_strobe_trigger=choice, strobe_trigger=other)

    effect.audio_data_updated(
        _Analysis(*(set(TRIGGER_ACCESSORS.values()) - {accessor}))
    )
    assert not effect.bass_strobe_overlay.any()

    effect.audio_data_updated(_Analysis(accessor))
    assert effect.bass_strobe_overlay.any()


@pytest.mark.parametrize(("choice", "accessor"), TRIGGER_ACCESSORS.items())
def test_percussive_strobe_fires_on_its_trigger_only(
    choice: str, accessor: str
) -> None:
    other = "kick" if choice != "kick" else "snare"
    effect = _strobe(strobe_trigger=choice, bass_strobe_trigger=other)

    effect.audio_data_updated(
        _Analysis(*(set(TRIGGER_ACCESSORS.values()) - {accessor}))
    )
    assert len(effect.hits) == 0

    effect.audio_data_updated(_Analysis(accessor))
    assert len(effect.hits) == 1


def test_both_triggers_are_read_every_frame() -> None:
    # The tempo tracker and the drums detector only follow the music while
    # they are read, so a trigger is read even while its strobe waits.
    effect = _strobe(bass_strobe_trigger="tempo beat", strobe_trigger="hi-hat")
    for _ in range(3):
        analysis = _Analysis("bpm_beat_now", "hat_now")
        effect.audio_data_updated(analysis)
        assert analysis.read == ["bpm_beat_now", "hat_now"]


def test_a_new_trigger_applies_on_config_update() -> None:
    effect = _strobe()
    effect.update_config({"bass_strobe_trigger": "kick", "strobe_trigger": "hi-hat"})
    assert effect.bass_strobe_trigger == "kick_now"
    assert effect.strobe_trigger == "hat_now"


@pytest.mark.parametrize("value", ["Kick", "bass", "", None, 1])
def test_unknown_triggers_are_refused(value: object) -> None:
    with pytest.raises(ValidationError):
        Strobe.Config.model_validate({"bass_strobe_trigger": value})


def test_the_bass_strobe_waits_a_fifth_of_a_second() -> None:
    effect = _strobe(bass_strobe_trigger="kick", bass_strobe_decay_rate=0.5)
    music = _Analysis("kick_now")

    def strobes_at(seconds: float) -> bool:
        effect.bass_strobe_overlay[:] = 0.0
        music.now = seconds
        effect.audio_data_updated(music)
        return bool(effect.bass_strobe_overlay.any())

    assert [strobes_at(at) for at in (1.0, 1.1, 1.19, 1.25, 1.4, 1.5)] == [
        True,
        False,
        False,
        True,
        False,
        True,
    ]


def test_the_colour_shifts_once_in_each_delay() -> None:
    effect = _strobe(color_step=0.25, color_shift_delay=0.5)
    music = _Analysis()

    def color_at(seconds: float) -> float:
        music.now = seconds
        effect.audio_data_updated(music)
        return effect.color_idx

    assert [color_at(at) for at in (1.0, 1.25, 1.5, 1.75, 2.0, 2.5)] == [
        0.25,
        0.25,
        0.25,
        0.5,
        0.5,
        0.75,
    ]
