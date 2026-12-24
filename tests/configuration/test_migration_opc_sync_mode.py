"""The step that keeps stored Open Pixel Control devices on UDP."""

import pytest

from ledfx.configuration.migrations import CURRENT_SCHEMA_VERSION, run_migrations
from ledfx.configuration.migrations.opc_sync_mode import keep_opc_on_udp

WALL = {"name": "Wall", "ip_address": "192.0.2.1", "pixel_count": 10}


def stored(
    config: object, device_type: str = "open_pixel_control"
) -> dict[str, object]:
    return {"devices": [{"id": "wall", "type": device_type, "config": config}]}


def test_a_stored_device_stays_on_udp() -> None:
    migrated = keep_opc_on_udp(stored(WALL))
    assert migrated == stored({**WALL, "sync_mode": "UDP"})
    assert keep_opc_on_udp(migrated) == migrated


@pytest.mark.parametrize(
    "raw",
    [
        stored({**WALL, "sync_mode": "TCP"}),
        stored(WALL, "ddp"),
        stored("not settings"),
        {"devices": ["not a device"]},
        {"devices": None},
        {},
    ],
)
def test_the_rest_is_left_alone(raw: dict[str, object]) -> None:
    assert keep_opc_on_udp(raw) == raw


def test_the_step_runs() -> None:
    raw = {**stored(WALL), "schema_version": 13}
    out = run_migrations(raw)
    assert out["schema_version"] == CURRENT_SCHEMA_VERSION
    assert out["devices"] == stored({**WALL, "sync_mode": "UDP"})["devices"]
