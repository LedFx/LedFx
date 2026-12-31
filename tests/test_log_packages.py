"""The packages in the log, which LedFx writes there as it starts with -vv."""

import logging
from pathlib import Path

import pytest

from ledfx.utils import log_packages


def test_a_package_that_pip_left_half_removed_is_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """pip can leave a folder without the file that has the package's name."""
    (tmp_path / "~umpy-1.26.4.dist-info").mkdir()
    whole = tmp_path / "whole-1.2.dist-info"
    whole.mkdir()
    (whole / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: whole\nVersion: 1.2\n"
    )
    monkeypatch.syspath_prepend(tmp_path)
    caplog.set_level(logging.DEBUG, logger="ledfx.utils")

    log_packages()

    assert any("whole" in line and "1.2" in line for line in caplog.messages)
    assert not any("None" in message for message in caplog.messages)
