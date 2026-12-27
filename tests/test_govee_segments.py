"""A Govee frame counts its segments in one byte: the setting stops at 255."""

import json
from pathlib import Path

import numpy as np
import pytest
from ledfx_senders.encoders import encode_govee
from pydantic import ValidationError

from ledfx.configuration.migrations.govee_segments import (
    MOST_SEGMENTS,
    fit_govee_segments,
)
from ledfx.configuration.migrations.report import MigrationReport
from ledfx.configuration.store import ConfigStore
from ledfx.devices.govee import MAX_SEGMENTS, Govee

LAMP = {"name": "lamp", "ip_address": "127.0.0.1"}


def test_the_most_segments_a_frame_can_hold_is_the_limit() -> None:
    encode_govee(np.zeros((MAX_SEGMENTS, 3), dtype=np.uint8), False)
    with pytest.raises(ValueError):
        encode_govee(np.zeros((MAX_SEGMENTS + 1, 3), dtype=np.uint8), False)


def test_more_segments_are_refused() -> None:
    Govee.Config.model_validate({**LAMP, "pixel_count": MAX_SEGMENTS})
    too_many: dict[str, object] = {**LAMP, "pixel_count": MAX_SEGMENTS + 1}
    with pytest.raises(ValidationError):
        Govee.Config.model_validate(too_many)


def _govee(segments: object) -> dict[str, object]:
    return {"id": "lamp", "type": "govee", "config": {**LAMP, "pixel_count": segments}}


def test_the_migration_keeps_the_limit_the_setting_has() -> None:
    assert MOST_SEGMENTS == MAX_SEGMENTS


@pytest.mark.parametrize("segments", [300, "300", 300.0])
def test_a_stored_light_with_more_segments_loads_with_the_most(
    tmp_path: Path, segments: object
) -> None:
    """Such a light never streamed. The most a frame holds keeps more of the
    effect than the default of 1, one color on the whole lamp."""
    (tmp_path / "config.json").write_text(
        json.dumps(
            {
                "schema_version": 6,
                "devices": [_govee(segments)],
                "flush_on_deactivate": True,
            }
        )
    )
    config = ConfigStore.load(str(tmp_path)).data
    (device,) = config.devices
    assert device.config["pixel_count"] == MAX_SEGMENTS
    Govee.Config.model_validate(device.config)
    assert config.migration_report is not None
    report = json.loads((tmp_path / config.migration_report.file).read_text())
    assert report["removed"] == [
        {
            "path": "devices.lamp.config.pixel_count",
            "reason": "a Govee light has at most 255 segments: "
            "it had 300, and has 255 now",
            "code": "too_many_segments",
            "missing": None,
            "thing": {"kind": "device", "id": "lamp"},
        }
    ]


@pytest.mark.parametrize(
    "segments", [1, MAX_SEGMENTS, "255", 300.5, "many", True, None]
)
def test_the_migration_leaves_what_fits_or_is_not_a_count_alone(
    segments: object,
) -> None:
    raw: dict[str, object] = {"devices": [_govee(segments)]}
    report = MigrationReport()
    assert fit_govee_segments(raw, report) == raw
    assert report.is_empty


def test_the_migration_leaves_other_devices_and_malformed_entries_alone() -> None:
    wled = {"id": "w", "type": "wled", "config": {"pixel_count": 300}}
    no_config = {"id": "g", "type": "govee"}
    raw: dict[str, object] = {"devices": ["junk", wled, no_config], "port": 1}
    report = MigrationReport()
    assert fit_govee_segments(raw, report) == raw
    assert report.is_empty


@pytest.mark.parametrize("bad_id", [{}, {"id": 7}, {"id": None}])
def test_a_light_without_a_readable_id_is_left_for_the_quarantine(
    bad_id: dict[str, object],
) -> None:
    light = {"type": "govee", "config": {**LAMP, "pixel_count": 300}, **bad_id}
    raw: dict[str, object] = {"devices": [light]}
    report = MigrationReport()
    assert fit_govee_segments(raw, report) == raw
    assert report.is_empty


def test_a_very_long_id_is_not_in_the_report() -> None:
    report = MigrationReport()
    fit_govee_segments({"devices": [{**_govee(300), "id": "x" * 101}]}, report)
    (removed,) = report.removed
    assert removed["path"] == "devices.....config.pixel_count"
    assert removed["thing"] is None


def test_the_migration_twice_is_the_migration_once() -> None:
    once = fit_govee_segments({"devices": [_govee(300)]}, MigrationReport())
    assert once == {"devices": [_govee(MAX_SEGMENTS)]}
    second_report = MigrationReport()
    assert fit_govee_segments(once, second_report) == once
    assert second_report.is_empty
