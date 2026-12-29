"""The step that switches whoever updates to beatnn, once."""

import json
from pathlib import Path

import pytest

from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION
from ledfx.configuration.models import replace_model
from ledfx.configuration.store import ConfigStore

CONFIGS = Path(__file__).parents[1] / "configs"
LEDFX_2: dict[str, object] = {"configuration_version": "2.3.6"}


def _method_after_loading(tmp_path: Path, config: dict[str, object]) -> str:
    (tmp_path / "config.json").write_text(json.dumps(config), encoding="utf-8")
    store = ConfigStore.load(str(tmp_path))
    assert store.error is None
    return store.data.audio.tempo_method


@pytest.mark.parametrize(
    "written_by",
    [
        LEDFX_2,
        {**LEDFX_2, "schema_version": 20, "hosts": []},  # LedFx 2, after a newer one
        {"schema_version": 19},  # 3.0.0rc1, which offered beatnn
        {"schema_version": CURRENT_SCHEMA_VERSION - 1},
    ],
)
@pytest.mark.parametrize(
    "stored",
    [{"audio": {"tempo_method": "default", "delay_ms": 20}}, {"audio": {}}, {}],
)
def test_an_update_switches_everybody_to_beatnn(
    tmp_path: Path, written_by: dict[str, object], stored: dict[str, object]
) -> None:
    config = {"port": 1234, **written_by, **stored}
    assert _method_after_loading(tmp_path, config) == "beatnn"
    audio = ConfigStore.load(str(tmp_path)).data.audio
    assert audio.delay_ms == (20 if stored.get("audio") else 0)


@pytest.mark.parametrize("written_by", [LEDFX_2, {"schema_version": 19}])
@pytest.mark.parametrize("method", ["specflux", "beatnn"])
def test_another_method_stays(
    tmp_path: Path, written_by: dict[str, object], method: str
) -> None:
    config = {**written_by, "audio": {"tempo_method": method}}
    assert _method_after_loading(tmp_path, config) == method


def test_what_is_no_object_is_left_to_the_validation(tmp_path: Path) -> None:
    config: dict[str, object] = {"schema_version": 20, "port": 1234, "audio": "loud"}
    _method_after_loading(tmp_path, config)
    assert ConfigStore.load(str(tmp_path)).data.port == 1234


@pytest.mark.parametrize("written_by", [LEDFX_2, {"schema_version": 19}])
def test_who_goes_back_after_the_update_keeps_it(
    tmp_path: Path, written_by: dict[str, object]
) -> None:
    config = {**written_by, "audio": {"tempo_method": "default"}}
    assert _method_after_loading(tmp_path, config) == "beatnn"
    store = ConfigStore.load(str(tmp_path))
    store.data.audio = replace_model(store.data.audio, tempo_method="default")
    assert store.save_now()
    for _start in range(2):
        store = ConfigStore.load(str(tmp_path))
        assert store.data.audio.tempo_method == "default"
        assert store.save_now()


@pytest.mark.parametrize("name", sorted(path.name for path in CONFIGS.glob("*.json")))
def test_the_configs_of_older_releases_get_it(tmp_path: Path, name: str) -> None:
    config = json.loads((CONFIGS / name).read_text(encoding="utf-8"))
    assert _method_after_loading(tmp_path, config) == "beatnn"
