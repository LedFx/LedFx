"""What a running LedFx adds to a support package, and who gets the one being made."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

from ledfx.api.v2.core.jobs import Jobs
from ledfx.api.v2.models.devices import DeviceBase
from ledfx.api.v2.routes.devices import list_devices
from ledfx.api.v2.routes.virtuals import list_virtuals
from ledfx.devices.wled import WLEDDevice
from ledfx.frame_times import FrameTimes
from ledfx.settings import ConfigNotLoaded
from ledfx.support_package import Facts, Plain, SupportPackage, build

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

# LedFx measures a light over a second (ledfx.frame_times).
_LONGEST_MEASURE_S = 2.5

# By the jobs of the LedFx that makes it: each LedFx has its own.
_being_made: WeakKeyDictionary[Jobs, asyncio.Task[SupportPackage]] = WeakKeyDictionary()


async def support_package(ledfx: "LedFxCore", jobs: Jobs) -> SupportPackage:
    """The support package of now. Who asks while one is being made gets that one.

    The work ends by itself when a client goes, as a thread can't be stopped. LedFx
    keeps nothing of it. Loop only."""
    task = _being_made.get(jobs)
    if task is None:
        task = asyncio.create_task(_make(ledfx))
        _being_made[jobs] = task
        task.add_done_callback(lambda _done: _being_made.pop(jobs, None))
    return await asyncio.shield(task)


async def _make(ledfx: "LedFxCore") -> SupportPackage:
    facts = await _facts(ledfx)
    return await asyncio.to_thread(build, ledfx.config_dir, facts)


async def _facts(ledfx: "LedFxCore") -> Facts:
    frame_times = await _measured(ledfx)
    sound = ledfx.audio_service.input_status()
    inputs = [*sound.inputs, *([] if sound.missing is None else [sound.missing])]
    config: Mapping[str, object] | None = None
    with suppress(ConfigNotLoaded):
        # With the secrets, to find them in the other texts: they don't stay in it.
        config = ledfx.settings.export(include_secrets=True)
    return Facts(
        about={
            "offline": ledfx.offline_mode,
            "settings_saved": ledfx.settings.why_nothing_is_saved is None,
            "restart_required": ledfx.settings.restart_required,
            "lights_off": ledfx.devices.lights_off,
            "sending_paused": ledfx.virtuals.paused,
            "sound": Plain(sound.state),
            "sound_inputs": [
                {
                    "input": known.full_name,
                    "kind": Plain(known.kind),
                    "chosen": known.id == sound.chosen_id,
                    "open": known.id == sound.active_id,
                    "there": known is not sound.missing,
                }
                for known in inputs
            ],
        },
        lights={
            "lights": await _or_why_not(lambda: _lights(ledfx, frame_times)),
            "devices": await _or_why_not(lambda: _devices(ledfx)),
        },
        config=config,
        sound_inputs=[known.full_name for known in inputs],
    )


async def _or_why_not(
    ask: Callable[[], Awaitable[Sequence[Mapping[str, object]]]],
) -> object:
    """What ask tells. A LedFx in which something is broken still gives the rest."""
    try:
        return await ask()
    except Exception as error:
        _LOGGER.exception("A part of the support package is missing")
        return {"not_known": Plain(type(error).__name__)}


async def _measured(ledfx: "LedFxCore") -> dict[str, FrameTimes]:
    """How fast each light is drawn that shows something, by its id."""
    active = [virtual.id for virtual in ledfx.virtuals.values() if virtual.active]
    measured: dict[str, FrameTimes] = {}
    all_measured = asyncio.Event()

    def keep(virtual_id: str, times: FrameTimes) -> None:
        measured[virtual_id] = times
        if len(measured) == len(active):
            all_measured.set()

    def keep_for(virtual_id: str) -> Callable[[FrameTimes], None]:
        return lambda times: keep(virtual_id, times)

    stops = [ledfx.frame_timer.watch(one, keep_for(one)) for one in active]
    try:
        if active:
            async with asyncio.timeout(_LONGEST_MEASURE_S):
                await all_measured.wait()
    except TimeoutError:
        pass  # one that isn't drawn, which is worth to know
    finally:
        for stop in stops:
            stop()
    return measured


async def _lights(
    ledfx: "LedFxCore", frame_times: Mapping[str, FrameTimes]
) -> list[Mapping[str, object]]:
    shown: list[Mapping[str, object]] = []
    for light in await list_virtuals(ledfx):
        about: dict[str, object] = {
            "light": light.id,
            "active": light.active,
            "effect": getattr(light.effect, "type", None),
            "leds": light.led_count,
        }
        if (times := frame_times.get(light.id)) is not None:
            about |= {
                "frames_per_second": times.fps,
                "wanted_frames_per_second": times.target_fps,
                "longest_gap_ms": times.longest_gap_s * 1000,
            }
        shown.append(about)
    return shown


async def _devices(ledfx: "LedFxCore") -> list[Mapping[str, object]]:
    shown: list[Mapping[str, object]] = []
    for device in await list_devices(ledfx):
        if not isinstance(device, DeviceBase):
            shown.append({"loaded": False})
            continue
        running = ledfx.devices.get(device.id)
        about: dict[str, object] = {
            "device": device.id,
            "type": None if running is None else running.type,
            "leds": device.pixel_count,
            "online": device.online,
            "contact": Plain(device.contact),
        }
        if device.trouble is not None:
            told = device.trouble.message
            since = device.trouble.since.astimezone().replace(tzinfo=None)
            about["trouble"] = Plain(told.key if told else "without a key")
            about["trouble_since"] = Plain(since.isoformat(" ", "seconds"))
        if isinstance(running, WLEDDevice) and running.last_answer is not None:
            about["wled_version"] = running.last_answer.info.ver
            about["wled_answered_s_ago"] = time.monotonic() - running.last_answer.at
        shown.append(about)
    return shown
