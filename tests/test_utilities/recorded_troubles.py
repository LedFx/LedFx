"""Every trouble an integration had, for tests: one may be over a moment later,
so a test that polls Integration.trouble can miss it."""

import asyncio

import pytest

from ledfx.trouble import Trouble, TroubleCode, trouble_after_failure


class RecordedTroubles:
    """Records from when it is made until the end of the test."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._troubles: list[Trouble] = []
        monkeypatch.setattr("ledfx.integrations.trouble_after_failure", self._record)

    def _record(
        self, previous: Trouble | None, reason: str, code: TroubleCode
    ) -> Trouble:
        trouble = trouble_after_failure(previous, reason, code)
        self._troubles.append(trouble)
        return trouble

    @property
    def codes(self) -> list[TroubleCode | None]:
        return [trouble.code for trouble in self._troubles]

    async def first(self, reason: str) -> Trouble:
        """The first trouble with this reason, once there is one."""
        async with asyncio.timeout(10):
            while True:
                for trouble in self._troubles:
                    if trouble.reason == reason:
                        return trouble
                await asyncio.sleep(0.01)
