"""Test patterns: a client lights single pixels of a device, to find out where
they are."""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray

from ledfx.color import parse_color
from ledfx.configuration.fields import DeviceId
from ledfx.configuration.models import PatternPart
from ledfx.errors import Invalid, LedFxError, NotReady
from ledfx.messages import Message
from ledfx.utils import pixel_range_problem

if TYPE_CHECKING:
    from ledfx.core import LedFxCore
    from ledfx.devices import Device

# Seconds until a pattern is sent again. A WLED goes back to its own effect
# after its timeout, 1 s or more, and LedFx may have nothing that draws.
RESEND_S = 0.5
# Seconds a device that was off gets to connect.
CONNECT_TIMEOUT_S = 5.0


@dataclass(frozen=True)
class _ShownPattern:
    device: "Device"
    end_timer: asyncio.TimerHandle
    sending: asyncio.Task[None]

    def stop(self) -> None:
        self.end_timer.cancel()
        self.sending.cancel()


class DevicePatterns:
    """The test patterns that devices show in place of what runs on them. Each
    ends after a time, so none stays when its client is gone. Runtime only, and
    loop only. The DeviceManager owns it."""

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx
        self._shown: dict[str, _ShownPattern] = {}

    async def show(
        self, device_id: DeviceId, parts: Sequence[PatternPart], duration_s: float
    ) -> None:
        """Show parts on a device for duration_s seconds, in place of the
        pattern it shows. Turns the device on. Raises NotReady when it is
        offline, and Invalid for a part past its last pixel."""
        device = self._ledfx.devices.get_or_raise(device_id)
        device.open_for_pattern()
        try:
            await _wait_until_online(device)
            # It can have been deleted meanwhile.
            device = self._ledfx.devices.get_or_raise(device_id)
            _ensure_on_device(parts, device.pixel_count)
        except LedFxError:
            device.close_unless_pattern()
            self._ledfx.virtuals.check_and_deactivate_devices()
            raise
        shown = self._shown.get(device.id)
        if shown is not None:
            shown.stop()
        device.show_pattern(self._frame(device, parts))
        self._shown[device.id] = _ShownPattern(
            device,
            self._ledfx.loop.call_later(duration_s, self.end, device_id),
            self._ledfx.loop.create_task(self._keep_sending(device, parts)),
        )

    def end(self, device_id: DeviceId, *, to_black: bool = False) -> None:
        """Show again what runs on the device, or turn it off. Does nothing
        when it shows no pattern."""
        shown = self._shown.pop(device_id, None)
        if shown is None:
            return
        shown.stop()
        shown.device.end_pattern(to_black=to_black)
        self._ledfx.virtuals.check_and_deactivate_devices()

    def end_all(self) -> None:
        """As LedFx stops: what runs on the devices doesn't show again."""
        for shown in list(self._shown.values()):
            self.end(shown.device.id, to_black=True)

    async def _keep_sending(
        self, device: "Device", parts: Sequence[PatternPart]
    ) -> None:
        while True:
            await device.send_pattern()
            await asyncio.sleep(RESEND_S)
            # The brightness or the number of pixels may have changed.
            device.show_pattern(self._frame(device, parts))

    def _frame(
        self, device: "Device", parts: Sequence[PatternPart]
    ) -> NDArray[np.float64]:
        """The device's pixels: a later part covers an earlier one, and the
        rest is black."""
        frame = np.zeros((device.pixel_count, 3))
        for part in parts:
            frame[part.start : part.end + 1] = parse_color(part.color)
        return frame * self._ledfx.config.global_brightness


async def _wait_until_online(device: "Device") -> None:
    if not await device.wait_until_output_settles(CONNECT_TIMEOUT_S):
        raise NotReady(
            Message(
                "device_still_connecting",
                '"{name}" is still connecting. Try again.',
                name=device.name,
            )
        )
    trouble = device.trouble
    if trouble is not None:
        raise NotReady(trouble.told)


def _ensure_on_device(parts: Sequence[PatternPart], pixel_count: int) -> None:
    for index, part in enumerate(parts):
        problem = pixel_range_problem(pixel_count, part.start, part.end)
        if problem is not None:
            field, reason, reason_of_v1 = problem
            raise Invalid(
                reason, loc=("body", "parts", index, field), with_ids=reason_of_v1
            )
