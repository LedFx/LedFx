"""The step that gives E1.31 devices at most the 512 channels that a universe has."""

import json
import logging
from pathlib import Path
from unittest.mock import ANY

import pytest

from ledfx.configuration.migrations.report import MigrationReport
from ledfx.configuration.migrations.sacn_universe_size import fit_sacn_universes
from ledfx.configuration.store import ConfigStore
from ledfx.devices.e131 import E131Device, channel_layout
from ledfx.errors import RefusedConfig
from tests.test_utilities.logged import logged

# As LedFx 2.2.1 stores one.
STAGE = {
    "name": "Stage",
    "ip_address": "127.0.0.1",
    "pixel_count": 170,
    "universe": 1,
    "channel_offset": 0,
}


def _device(size: object, **changes: object) -> dict[str, object]:
    config = {**STAGE, "universe_size": size}
    return {"id": "stage", "type": "e131", "config": config, **changes}


def _load(folder: Path, size: object) -> ConfigStore:
    stored = {"configuration_version": "2.3.6", "devices": [_device(size)]}
    (folder / "config.json").write_text(json.dumps(stored))
    return ConfigStore.load(str(folder))


@pytest.mark.parametrize("size", [1000, "1000", 1000.0])
def test_a_device_of_ledfx_2_with_too_many_channels_works(
    tmp_path: Path, size: object, caplog: pytest.LogCaptureFixture
) -> None:
    refused = E131Device.Config.model_validate({**STAGE, "universe_size": size})
    with pytest.raises(RefusedConfig):
        channel_layout(refused)

    with caplog.at_level(logging.INFO):
        config = _load(tmp_path, size).data
    (device,) = config.devices
    layout = channel_layout(E131Device.Config.model_validate(device.config))
    assert device.config["universe_size"] == 512
    assert (list(layout.universes), layout.channel_count) == ([1], 510)
    step = "ledfx.configuration.migrations.sacn_universe_size"
    [entry] = logged(caplog, step, logging.INFO)
    assert "Stage" in entry.getMessage()
    assert config.migration_report is not None
    report = json.loads((tmp_path / config.migration_report.file).read_text())
    [removed] = [
        each for each in report["removed"] if each["path"].endswith("universe_size")
    ]
    assert removed == {
        "path": f"devices.{device.id}.config.universe_size",
        "reason": ANY,
        "code": "too_many_channels_in_a_universe",
        "missing": None,
        "thing": {"kind": "device", "id": device.id},
    }


@pytest.mark.parametrize("size", [510, 512])
def test_a_device_with_channels_that_fit_keeps_them(tmp_path: Path, size: int) -> None:
    (device,) = _load(tmp_path, size).data.devices
    assert device.config["universe_size"] == size


@pytest.mark.parametrize(
    "entry",
    [
        _device(510),
        _device(512),
        _device("many"),
        _device(None),
        _device(1000, type="artnet"),
        _device(1000, id=7),  # goes to the quarantine
        {"id": "stage", "type": "e131"},
        "not a device",
    ],
)
def test_the_rest_is_left_alone(entry: object) -> None:
    raw: dict[str, object] = {"devices": [entry], "port": 1}
    report = MigrationReport()
    assert fit_sacn_universes(raw, report) == raw
    assert report.is_empty


def test_the_step_twice_is_the_step_once() -> None:
    once = fit_sacn_universes({"devices": [_device(1000)]}, MigrationReport())
    assert once == {"devices": [_device(512)]}
    report = MigrationReport()
    assert fit_sacn_universes(once, report) == once
    assert report.is_empty
