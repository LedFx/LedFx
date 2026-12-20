import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.configuration.legacy_schema import (
    SNAPSHOT,
    normalise,
    property_orders,
    render_legacy_schema,
    write_snapshot,
)

PLUGIN_KINDS = ("devices", "effects", "integrations")
REPOSITORY = Path(__file__).resolve().parents[2]
# Run with the path to write to as its argument.
WRITE_SNAPSHOT_TO_ARGUMENT = (
    "import sys; from tests.configuration.legacy_schema import write_snapshot;"
    " write_snapshot(sys.argv[1])"
)


def test_legacy_schema_is_unchanged() -> None:
    with open(SNAPSHOT, encoding="utf-8") as file:
        expected = json.load(file)
    current = normalise(render_legacy_schema())
    assert sorted(current) == sorted(expected)
    for kind in expected:
        if kind in PLUGIN_KINDS:
            # Some plugins only register where their optional deps import
            # (platform/Python version): compare what exists here, and refuse
            # plugins that are missing from the snapshot.
            assert set(current[kind]) <= set(expected[kind]), (
                f"new {kind} not in snapshot"
            )
            for name in current[kind]:
                assert current[kind][name] == expected[kind][name], (
                    f"drift in {kind}.{name}"
                )
                assert property_orders(current[kind][name]) == property_orders(
                    expected[kind][name]
                )
        else:
            assert current[kind] == expected[kind], f"legacy schema drift in {kind}"
            assert property_orders(current[kind]) == property_orders(expected[kind])


def write_snapshot_with_hash_seed(path: Path, seed: str) -> bytes:
    """Write the snapshot to path from a new interpreter whose string
    hashes use seed, and return what it wrote. Set order depends on the
    seed, which differs between processes, never within one."""
    subprocess.run(
        [
            sys.executable,
            "-c",
            WRITE_SNAPSHOT_TO_ARGUMENT,
            str(path),
        ],
        cwd=REPOSITORY,
        env={**os.environ, "PYTHONHASHSEED": seed},
        check=True,
        timeout=120,
    )
    return path.read_bytes()


def test_writing_the_snapshot_twice_gives_the_same_bytes(tmp_path: Path) -> None:
    first = write_snapshot_with_hash_seed(tmp_path / "first.json", "1")
    second = write_snapshot_with_hash_seed(tmp_path / "second.json", "2")
    assert first == second


def test_the_snapshot_can_be_written_to_a_bare_file_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    write_snapshot("snapshot.json")
    assert json.loads((tmp_path / "snapshot.json").read_text(encoding="utf-8"))
