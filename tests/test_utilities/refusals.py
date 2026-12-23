"""The record of what the tests' guards refused.

LedFx survives most refusals, so each one is recorded, and tests/conftest.py
fails the test that was running.
"""

import json
import os
import traceback
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

# The file that each guarded process appends its refusals to.
RECORD_VARIABLE = "LEDFX_TEST_REFUSALS"
_STACK_DEPTH = 12


def record(what: str) -> None:
    """Record that a guard refused what, and where that was asked for."""
    # Without Python's own frames of an import, which would crowd out who asked.
    frames = [
        frame
        for frame in traceback.extract_stack()
        if not frame.filename.startswith("<frozen importlib")
    ]
    stack = "".join(traceback.format_list(frames[-_STACK_DEPTH:]))
    refusal = f"{what}, from process {os.getpid()}:\n{stack}"
    with open(os.environ[RECORD_VARIABLE], "a", encoding="utf-8") as refusals:
        refusals.write(json.dumps(refusal) + "\n")


class Refusals:
    """What the guards refused, in every guarded process, since it was last
    asked."""

    def __init__(self, record: Path) -> None:
        self._record = record
        self._read_to = 0

    def take(self) -> list[str]:
        """The refusals that nobody has taken yet."""
        with self._record.open("rb") as record:
            record.seek(self._read_to)
            lines = record.readlines()
            self._read_to = record.tell()
        return [json.loads(line) for line in lines]

    @contextmanager
    def expected(self, what: str) -> Generator[None, None, None]:
        """For a test of the guard: the block must have what refused, and
        nothing else."""
        assert self.take() == []
        yield
        refusals = self.take()
        assert refusals, "nothing was refused"
        for refusal in refusals:
            assert what in refusal.partition("\n")[0], refusal
