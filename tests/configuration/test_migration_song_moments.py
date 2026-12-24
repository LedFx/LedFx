"""The moments of songs leave the Spotify integration (schema_version 14 -> 15)."""

import json
import os
from collections.abc import Sequence
from pathlib import Path

import pytest

from ledfx.configuration.migrations import run_migrations
from ledfx.configuration.migrations.report import MigrationReport
from ledfx.configuration.migrations.song_moments import (
    give_ledfx_the_song_moments,
    read_trigger,
    song_name_of,
)
from ledfx.configuration.models import SongMoment
from ledfx.configuration.store import QUARANTINE_FILE_NAME, ConfigStore
from ledfx.ids import IdKind, is_id

RELEASE_2_2_1 = Path(__file__).parent.parent / "configs" / "release_2_2_1.json"
Raw = dict[str, object]
OF_2_2_1: Raw = {"configuration_version": "2.3.6"}


def spotify(data: object, on: bool = True, integration_id: str = "int_1") -> Raw:
    return {"id": integration_id, "type": "spotify", "active": on, "data": data}


def moved(*integrations: Raw) -> tuple[Raw, MigrationReport]:
    report = MigrationReport()
    raw: Raw = {"integrations": list(integrations)}
    return give_ledfx_the_song_moments(raw, report), report


def moments_in(raw: Raw) -> list[SongMoment]:
    stored = raw["song_moments"]
    assert isinstance(stored, list)
    return [SongMoment.model_validate(moment) for moment in stored]


def scenes_and_times(moments: Sequence[SongMoment]) -> list[tuple[str, object]]:
    return [(moment.scene_id, moment.position_ms) for moment in moments]


def loaded(folder: Path, config: Raw) -> ConfigStore:
    (folder / "config.json").write_text(json.dumps(config), "utf-8")
    return ConfigStore.load(str(folder))


def kept_codes(report: MigrationReport) -> list[str]:
    return [kept["code"] for kept in report.kept]


def test_a_moment_knows_its_song() -> None:
    out, report = moved(
        spotify({"scn_1": {"abc-1000": ["abc", "Halo - Live - Beyoncé", 1000]}})
    )
    [moment] = moments_in(out)
    assert is_id(IdKind.SONG_MOMENT, moment.id)
    assert moment.model_dump(exclude={"id"}) == {
        "scene_id": "scn_1",
        "title": "Halo - Live",
        "artist": "Beyoncé",
        "song_id": "abc",
        "duration_ms": None,
        "position_ms": 1000,
    }
    assert out["integrations"] == [spotify({"scn_1": {}})]
    assert report.is_empty


@pytest.mark.parametrize(
    "name", ["Song", "Song - Band", "A - B - C", " - Band", "Song - ", " - ", ""]
)
def test_v1_gets_the_name_of_a_song_back_as_it_was(name: str) -> None:
    song = read_trigger(["abc", name, 1])
    assert song is not None
    assert song_name_of(song.title, song.artist) == name


def test_the_same_file_gives_the_same_ids_and_twice_changes_nothing() -> None:
    data = {"scn_1": {"a-1": ["a", "A", 1], "a-2.5": ["a", "A", 2.5]}}
    first, _report = moved(spotify(data))
    assert moved(spotify(data))[0] == first
    assert give_ledfx_the_song_moments(first, MigrationReport()) == first
    # As v1 exports it, beside the moments.
    again: Raw = {**first, "integrations": [spotify(data)]}
    assert give_ledfx_the_song_moments(again, MigrationReport()) == first


@pytest.mark.parametrize(
    "trigger",
    [
        ["abc", "Song", "61500"],
        ["abc", "Song", None],
        ["abc", "Song", True],
        ["abc", "Song", float("nan")],
        ["abc", None, 1000],
        [5, "Song", 1000],
        ["abc", "Song"],
        ["abc", "Song", 1000, "more"],
    ],
)
def test_a_trigger_that_cannot_be_read_stays_and_is_reported(trigger: object) -> None:
    good = ["abc", "Song", 7]
    out, report = moved(spotify({"scn_1": {"odd": trigger, "abc-7": good}}))
    assert out["integrations"] == [spotify({"scn_1": {"odd": trigger}})]
    assert scenes_and_times(moments_in(out)) == [("scn_1", 7)]
    [kept] = report.kept
    assert (kept["code"], kept["path"]) == (
        "unreadable_song_moment",
        "integrations.int_1.data.scn_1.odd",
    )
    assert kept["thing"] == {"kind": "scene", "id": "scn_1"}


def test_what_two_integrations_have_both_is_there_once() -> None:
    data = {"scn_1": {"a-1": ["a", "A", 1]}, "scn_2": {"a-1": ["a", "A", 1]}}
    out, _report = moved(spotify(data), spotify(data, integration_id="int_2"))
    assert scenes_and_times(moments_in(out)) == [("scn_1", 1), ("scn_2", 1)]


def test_a_position_that_v1_stored_as_a_float_is_the_same() -> None:
    out, _report = moved(
        spotify({"scn_1": {"a-1000": ["a", "A", 1000]}}),
        spotify({"scn_1": {"a-1000.0": ["a", "A", 1000.0]}}, integration_id="int_2"),
    )
    assert scenes_and_times(moments_in(out)) == [("scn_1", 1000)]


def test_of_two_scenes_at_one_moment_the_one_that_started_is_first() -> None:
    out, _report = moved(
        spotify({"scn_off": {"a-1": ["a", "A", 1]}}, on=False),
        spotify({"scn_on": {"a-1": ["a", "A", 1]}}, integration_id="int_2"),
    )
    assert scenes_and_times(moments_in(out)) == [("scn_on", 1), ("scn_off", 1)]


@pytest.mark.parametrize(
    ("data", "codes"),
    [
        ({"scn_1": {"a-1": ["a", "A", 1]}}, ["song_moments_start_again"]),
        ({"scn_1": {}}, []),
    ],
)
def test_moments_of_an_integration_that_is_off_are_reported(
    data: Raw, codes: list[str]
) -> None:
    _out, report = moved(spotify(data, on=False))
    assert kept_codes(report) == codes


@pytest.mark.parametrize(
    "damaged",
    [
        {"integrations": "none"},
        {"scenes": []},
        {"song_moments": {}},
        {"integrations": [5, spotify([]), {"type": "spotify"}], "scenes": {"s": 5}},
    ],
)
def test_a_damaged_config_is_left_for_the_loader(damaged: Raw) -> None:
    raw: Raw = {"integrations": [spotify({"s": {"a-1": ["a", "A", 1]}})], **damaged}
    assert give_ledfx_the_song_moments(raw, MigrationReport()) == raw


def test_a_config_of_2_2_1_keeps_its_moment(tmp_path: Path) -> None:
    store = loaded(tmp_path, json.loads(RELEASE_2_2_1.read_text("utf-8")))
    assert store.error is None
    [moment] = store.data.song_moments
    assert (moment.song_id, moment.title, moment.position_ms) == (
        "song1",
        "Song One",
        0,
    )
    assert store.data.scenes[moment.scene_id].name == "Movie Night"
    before = store.data.song_moments
    assert ConfigStore.load(str(tmp_path)).data.song_moments == before


def test_2_2_1_kept_moments_of_an_integration_that_was_removed(tmp_path: Path) -> None:
    """It had them in the scenes, where they stayed."""
    scenes: Raw = {
        "party": {
            "name": "Party",
            "virtuals": {},
            "a-1": ["a", "A - B", 1],
            "a-2": ["a", "A - B", 2],
        },
        "calm": {"name": "Calm", "virtuals": {}},
    }
    store = loaded(tmp_path, {**OF_2_2_1, "scenes": scenes, "integrations": []})
    assert store.error is None
    assert not (tmp_path / QUARANTINE_FILE_NAME).exists()
    assert [
        (store.data.scenes[moment.scene_id].name, moment.position_ms)
        for moment in store.data.song_moments
    ] == [("Party", 1), ("Party", 2)]
    assert store.data.migration_report is not None
    report = json.loads(
        Path(os.path.join(tmp_path, store.data.migration_report.file)).read_text(
            "utf-8"
        )
    )
    [kept] = report["kept"]
    assert kept["code"] == "song_moments_start_again"
    assert store.data.scenes[kept["thing"]["id"]].name == "Party"


def test_a_scene_with_a_trigger_that_cannot_be_read_is_reported() -> None:
    report = MigrationReport()
    odd = ["a", "A", "five"]
    scene: Raw = {
        "name": "Party",
        "scene_tags": "x",
        "a-five": odd,
        "a-1": ["a", "A", 1],
    }
    out = give_ledfx_the_song_moments({"scenes": {"scn_1": scene}}, report)
    assert out["scenes"] == {
        "scn_1": {"name": "Party", "scene_tags": "x", "a-five": odd}
    }
    assert [(kept["code"], kept["path"]) for kept in report.kept] == [
        ("unreadable_song_moment", "scenes.scn_1.a-five"),
        ("song_moments_start_again", "scenes.scn_1"),
    ]


def test_an_older_ledfx_that_wrote_the_file_since_loses_no_moment() -> None:
    """It keeps what it doesn't know, and puts its own triggers in the scenes."""
    first = run_migrations(
        {
            **OF_2_2_1,
            "scenes": {"s": {"name": "S", "virtuals": {}, "a-1": ["a", "A", 1]}},
            "integrations": [{"id": "sp", "type": "spotify", "data": {}}],
        }
    )
    scenes = first["scenes"]
    assert isinstance(scenes, dict)
    [scene_id] = scenes
    scenes[scene_id]["b-2"] = ["b", "B", 2]
    again = run_migrations(first, 0)
    assert scenes_and_times(moments_in(again)) == [(scene_id, 1), (scene_id, 2)]
    assert moments_in(again)[0] == moments_in(first)[0]
