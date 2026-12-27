"""The step after which LedFx asks whether it may look for updates by itself."""

import json
from pathlib import Path

import pytest

from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION
from ledfx.configuration.store import ConfigStore

CONFIGS = Path(__file__).parents[1] / "configs"


def _loaded(tmp_path: Path, config: dict[str, object]) -> ConfigStore:
    (tmp_path / "config.json").write_text(json.dumps(config))
    store = ConfigStore.load(str(tmp_path))
    assert store.error is None
    return store


@pytest.mark.parametrize(
    ("stored", "after"),
    [
        ({"check_for_updates": True}, None),  # the default of a development build
        ({"check_for_updates": False}, False),
        ({}, None),
    ],
)
def test_a_yes_from_before_ledfx_asked_is_none(
    tmp_path: Path, stored: dict[str, object], after: bool | None
) -> None:
    store = _loaded(tmp_path, {"schema_version": 17, "port": 1234, **stored})
    assert store.data.check_for_updates is after
    assert store.data.port == 1234


@pytest.mark.parametrize("answer", [True, False, None])
def test_an_answer_stays(tmp_path: Path, answer: bool | None) -> None:
    version = CURRENT_SCHEMA_VERSION
    store = _loaded(tmp_path, {"schema_version": version, "check_for_updates": answer})
    assert store.data.check_for_updates is answer
    assert store.save_now()
    assert ConfigStore.load(str(tmp_path)).data.check_for_updates is answer


@pytest.mark.parametrize("name", sorted(path.name for path in CONFIGS.glob("*.json")))
def test_whoever_updates_from_an_older_release_is_asked(
    tmp_path: Path, name: str
) -> None:
    config = json.loads((CONFIGS / name).read_text(encoding="utf-8"))
    store = _loaded(tmp_path, config)
    assert store.data.check_for_updates is None
    # And LedFx writes no answer into the file by itself.
    assert store.save_now()
    stored = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert stored["check_for_updates"] is None
