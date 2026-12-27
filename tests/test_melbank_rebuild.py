"""A new melbanks.max_frequencies builds the melbanks again, unless a
melbank_collection was written by hand."""

from unittest.mock import MagicMock

import pytest

from ledfx.effects.audio import AudioAnalysisSource
from ledfx.settings import Settings
from tests.test_melbank_live_change import core, play_a_block, playing_source

__all__ = ["core"]  # a fixture

NEW = [500, 4000, 9000]


def maxima(source: AudioAnalysisSource) -> list[int]:
    """Where the melbanks that the next block uses end."""
    play_a_block(source)
    return list(source.melbanks.max_frequencies)


def settings_of(core: MagicMock) -> Settings:
    core.audio_service.apply_melbanks_config = MagicMock()
    return Settings(core)


def built(core: MagicMock) -> list[int]:
    return [entry.config.max_frequency for entry in core.config.melbank_collection]


def listening(core: MagicMock) -> tuple[Settings, AudioAnalysisSource]:
    """Settings whose melbank changes reach a source, as on an open stream."""
    settings = Settings(core)
    source = playing_source(core)
    core.audio_service.apply_melbanks_config = source.change_melbanks
    return settings, source


def test_a_change_while_listening(core: MagicMock) -> None:
    settings, source = listening(core)
    changed = settings.update({"melbanks": {"max_frequencies": NEW}})
    assert built(core) == NEW
    assert maxima(source) == NEW
    # v1 restarts LedFx for a changed melbank_collection.
    assert changed == {"melbanks"}
    assert not settings.restart_required


def test_a_change_with_no_source_counts_when_one_starts(core: MagicMock) -> None:
    playing_source(core)  # LedFx has filled the collection in
    settings = settings_of(core)
    settings.update({"melbanks": {"max_frequencies": NEW}})
    assert built(core) == []
    assert maxima(playing_source(core)) == NEW
    assert built(core) == NEW


def test_a_collection_that_runs_behind_the_setting_is_built_again(
    core: MagicMock,
) -> None:
    """The setting was changed when a change did nothing."""
    settings, _ = listening(core)
    entries = core.config.melbank_collection
    core.config.melbank_collection = [
        entries[0].model_copy(
            update={
                "config": entries[0].config.model_copy(update={"max_frequency": 100})
            }
        ),
        *entries[1:],
    ]
    settings.update({"melbanks": {"max_frequencies": NEW}})
    assert built(core) == NEW


@pytest.mark.parametrize(
    "change", [{"id": "bass"}, {"name": "My bass"}, {"min_frequency": 30}]
)
def test_a_collection_written_by_hand_stays(
    core: MagicMock, change: dict[str, object]
) -> None:
    settings, _ = listening(core)
    first, *others = core.config.melbank_collection
    if "id" in change:
        first = first.model_copy(update=change)
    else:
        first = first.model_copy(
            update={"config": first.config.model_copy(update=change)}
        )
    core.config.melbank_collection = [first, *others]
    before = built(core)
    settings.update({"melbanks": {"max_frequencies": NEW}})
    assert built(core) == before


def test_a_collection_sent_with_the_change_wins(core: MagicMock) -> None:
    settings, _ = listening(core)
    sent = [
        {
            "id": f"melbank-{i}",
            "config": {"name": f"Melbank {i}", "max_frequency": top},
        }
        for i, top in enumerate((300, 3000, 12000))
    ]
    settings.update({"melbanks": {"max_frequencies": NEW}, "melbank_collection": sent})
    assert built(core) == [300, 3000, 12000]


def test_another_melbank_setting_keeps_the_collection(core: MagicMock) -> None:
    settings, _ = listening(core)
    core.config.melbank_collection = [
        entry.model_copy(
            update={"config": entry.config.model_copy(update={"max_frequency": 900})}
        )
        for entry in core.config.melbank_collection
    ]
    settings.update({"melbanks": {"samples": 30}})
    assert built(core) == [900, 900, 900]


def test_a_change_that_fails_keeps_the_collection(core: MagicMock) -> None:
    settings, source = listening(core)
    before = built(core)
    core.events.fire_event = MagicMock(side_effect=RuntimeError("no"))
    with pytest.raises(RuntimeError):
        settings.update({"melbanks": {"max_frequencies": NEW}})
    assert built(core) == before
    # The source that already got the new ones goes back too.
    assert maxima(source) == before


def test_the_same_value_keeps_the_collection(core: MagicMock) -> None:
    settings, _ = listening(core)
    core.config.melbank_collection = [
        entry.model_copy(
            update={"config": entry.config.model_copy(update={"max_frequency": 900})}
        )
        for entry in core.config.melbank_collection
    ]
    settings.update(
        {"melbanks": {"max_frequencies": list(core.config.melbanks.max_frequencies)}}
    )
    assert built(core) == [900, 900, 900]


def test_starting_keeps_a_stored_collection(core: MagicMock) -> None:
    """Nothing is built again only because LedFx started."""
    playing_source(core)
    core.config.melbanks = core.config.melbanks.model_copy(
        update={"max_frequencies": NEW}
    )
    before = built(core)
    assert maxima(playing_source(core)) == before
    assert built(core) == before
