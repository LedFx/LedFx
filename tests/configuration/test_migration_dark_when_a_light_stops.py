"""The step that switches "Dark when a light stops" on for whoever updates."""

import json
from pathlib import Path

import pytest

from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION
from ledfx.configuration.store import ConfigStore

CONFIGS = Path(__file__).parents[1] / "configs"


def _load(tmp_path: Path, config: dict[str, object]) -> ConfigStore:
    (tmp_path / "config.json").write_text(json.dumps(config))
    store = ConfigStore.load(str(tmp_path))
    assert store.error is None
    return store


def _reported(store: ConfigStore) -> list[dict[str, object]]:
    """What the report says of this setting."""
    file = store.data.migration_report
    if file is None:
        return []
    report = json.loads((Path(store.config_dir) / file.file).read_text())
    return [
        entry
        for entry in report["removed"]
        if entry["code"] == "dark_when_a_light_stops"
    ]


@pytest.mark.parametrize("version", [{}, {"schema_version": 16}])
@pytest.mark.parametrize("setting", [{}, {"flush_on_deactivate": False}])
def test_an_update_switches_it_on_and_says_so(
    tmp_path: Path, version: dict[str, object], setting: dict[str, object]
) -> None:
    store = _load(tmp_path, {"port": 1234, **version, **setting})
    assert store.data.port == 1234
    assert store.data.flush_on_deactivate is True

    (entry,) = _reported(store)
    assert entry["path"] == "flush_on_deactivate" and entry["thing"] is None
    reason = entry["reason"]
    assert isinstance(reason, str)
    assert "Send to the lights" in reason and "under Advanced" in reason


def test_who_had_it_on_is_told_nothing(tmp_path: Path) -> None:
    store = _load(tmp_path, {"schema_version": 16, "flush_on_deactivate": True})
    assert store.data.flush_on_deactivate is True
    assert _reported(store) == []


@pytest.mark.parametrize("setting", [{}, {"flush_on_deactivate": False}])
def test_switched_off_after_the_update_it_stays_off(
    tmp_path: Path, setting: dict[str, object]
) -> None:
    config = {"schema_version": CURRENT_SCHEMA_VERSION, **setting}
    store = _load(tmp_path, config)
    assert store.data.flush_on_deactivate is False
    assert _reported(store) == []


def test_it_happens_once(tmp_path: Path) -> None:
    store = _load(tmp_path, {"port": 1234})
    store.data.flush_on_deactivate = False
    assert store.save_now()
    assert ConfigStore.load(str(tmp_path)).data.flush_on_deactivate is False


@pytest.mark.parametrize("name", sorted(path.name for path in CONFIGS.glob("*.json")))
def test_the_configs_of_older_releases_get_it(tmp_path: Path, name: str) -> None:
    config = json.loads((CONFIGS / name).read_text(encoding="utf-8"))
    was_on = config.get("flush_on_deactivate") is True
    store = _load(tmp_path, config)
    assert store.data.flush_on_deactivate is True
    assert len(_reported(store)) == (0 if was_on else 1)
