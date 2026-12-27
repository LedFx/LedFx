"""LedFx beside other programs on a busy computer."""

import os
import sys
from pathlib import Path

import psutil
import pytest

from tests.test_utilities.running_ledfx import start_ledfx


@pytest.mark.skipif(
    sys.platform == "win32", reason="LedFx takes a high priority on Windows"
)
@pytest.mark.timeout(120)
def test_ledfx_does_not_stand_back_for_other_programs(tmp_path: Path) -> None:
    ledfx = start_ledfx(tmp_path)
    try:
        assert psutil.Process(ledfx.process.pid).nice() == os.nice(0)
    finally:
        ledfx.kill()
