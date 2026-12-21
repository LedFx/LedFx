"""A malformed segment in config.json: it goes to the quarantine file, and the
virtual runs on its other segments."""

import json
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION
from ledfx.configuration.store import QUARANTINE_FILE_NAME, ConfigStore
from tests.test_utilities.virtuals_core import running_core


@pytest.fixture
def ledfx(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    yield from running_core(monkeypatch)


def test_the_other_segments_and_the_effect_start(
    ledfx: MagicMock, tmp_path: Path
) -> None:
    good: list[object] = [["strip", 0, 9, False], ["matrix", 0, 4, True]]
    malformed: list[object] = ["strip", 10, "19", False]
    room = {
        "id": "room",
        "config": {"name": "Room"},
        "segments": [good[0], malformed, good[1]],
        "effect": {"type": "rainbow", "config": {}},
    }
    stored = {"schema_version": CURRENT_SCHEMA_VERSION, "virtuals": [room]}
    config_json = tmp_path / "config.json"
    config_json.write_text(json.dumps(stored), encoding="utf-8")

    entries = ConfigStore.load(str(tmp_path)).data.virtuals
    ledfx.config.virtuals.extend(entries)
    ledfx.virtuals.create_from_config(entries)

    virtual = ledfx.virtuals.get("room")
    assert virtual is not None
    assert virtual.segments == good
    assert virtual.active is True
    saved = json.loads(config_json.read_text(encoding="utf-8"))
    assert saved["virtuals"][0]["segments"] == good
    quarantine = (tmp_path / QUARANTINE_FILE_NAME).read_text(encoding="utf-8")
    record = json.loads(quarantine)
    assert (record["path"], record["value"]) == ("virtuals.0.segments.1", malformed)
