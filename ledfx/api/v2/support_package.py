"""What a running LedFx adds to a support package, and who gets the one being made."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

from pydantic import BaseModel

from ledfx.api.v2.core.jobs import Jobs
from ledfx.api.v2.models.devices import DeviceBase, DeviceNotLoaded
from ledfx.api.v2.models.integrations import IntegrationBase, IntegrationNotLoaded
from ledfx.api.v2.models.trouble import Trouble
from ledfx.api.v2.routes.devices import list_devices
from ledfx.api.v2.routes.hubs import list_hubs
from ledfx.api.v2.routes.integrations import list_integrations
from ledfx.api.v2.routes.virtuals import list_virtuals
from ledfx.devices import Device
from ledfx.devices.wled import WLEDDevice
from ledfx.effects import Effect
from ledfx.frame_times import FrameTimes
from ledfx.settings import ConfigNotLoaded
from ledfx.support_package import (
    Facts,
    Plain,
    SupportPackage,
    build,
    made_of,
)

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
        task = asyncio.create_task(_make(ledfx, jobs))
        _being_made[jobs] = task
        task.add_done_callback(lambda _done: _being_made.pop(jobs, None))
    return await asyncio.shield(task)


async def _make(ledfx: "LedFxCore", jobs: Jobs) -> SupportPackage:
    facts = await _facts(ledfx, jobs)
    return await asyncio.to_thread(build, ledfx.config_dir, facts)


async def _facts(ledfx: "LedFxCore", jobs: Jobs) -> Facts:
    frame_times = await _measured(ledfx)
    sound = ledfx.audio_service.input_status()
    inputs = [*sound.inputs, *([] if sound.missing is None else [sound.missing])]
    not_saved = ledfx.settings.why_nothing_is_saved
    config: Mapping[str, object] | None = None
    with suppress(ConfigNotLoaded):
        # With the secrets, to find them in the other texts: they don't stay in it.
        config = ledfx.settings.export(include_secrets=True)
    return Facts(
        about={
            "offline": ledfx.offline_mode,
            "settings_saved": not_saved is None,
            "why_not_saved": None if not_saved is None else str(not_saved),
            "restart_required": ledfx.settings.restart_required,
            "lights_off": ledfx.devices.lights_off,
            "sending_paused": ledfx.virtuals.paused,
            "sound": {
                "state": Plain(sound.state),
                "reason": None if sound.reason is None else str(sound.reason),
                "inputs": [
                    {
                        "input": known.full_name,
                        "made_of": made_of(known.full_name),
                        "kind": Plain(known.kind),
                        "chosen": known.id == sound.chosen_id,
                        "open": known.id == sound.active_id,
                        "there": known is not sound.missing,
                    }
                    for known in inputs
                ],
            },
        },
        lights={
            "lights": await _or_why_not(lambda: _lights(ledfx, frame_times)),
            "devices": await _or_why_not(lambda: _devices(ledfx)),
            "hubs": await _or_why_not(lambda: _hubs(ledfx)),
            "connections": await _or_why_not(lambda: _connections(ledfx, jobs)),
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


def _trouble(trouble: Trouble | None) -> dict[str, object] | None:
    if trouble is None:
        return None
    since = trouble.since.astimezone().replace(tzinfo=None)
    return {
        "code": None if trouble.code is None else Plain(trouble.code),
        "since": Plain(since.isoformat(" ", "seconds")),  # as the log has its times
        "reason": trouble.reason,
    }


def _effect_type(effect: BaseModel | None) -> str | None:
    """Plain for one of LedFx's own: a light can be called "rain" too."""
    type_id = getattr(effect, "type", None)
    if not isinstance(type_id, str):
        return None
    return Plain(type_id) if type_id in Effect.registry() else type_id


async def _lights(
    ledfx: "LedFxCore", frame_times: Mapping[str, FrameTimes]
) -> list[Mapping[str, object]]:
    shown: list[Mapping[str, object]] = []
    for light in await list_virtuals(ledfx):
        times = frame_times.get(light.id)
        shown.append(
            {
                "light": light.name,
                "id": light.id,
                "own_light_of": light.device_id,
                "active": light.active,
                "streaming": light.streaming,
                "effect": _effect_type(light.effect),
                "pixels": light.pixel_count,
                "leds": light.led_count,
                "frames_per_second": None if times is None else round(times.fps, 1),
                "wanted_frames_per_second": None if times is None else times.target_fps,
                "longest_gap_ms": None
                if times is None
                else round(times.longest_gap_s * 1000, 1),
                "segments": [
                    [one.device_id, one.start, one.end, one.invert]
                    for one in light.segments
                ],
            }
        )
    return shown


async def _devices(ledfx: "LedFxCore") -> list[Mapping[str, object]]:
    shown: list[Mapping[str, object]] = []
    for device in await list_devices(ledfx):
        if isinstance(device, DeviceNotLoaded):
            shown.append(
                {
                    "device": device.name,
                    "id": device.id,
                    "type": device.type,
                    "loaded": False,
                    "why_not_loaded": device.reason,
                }
            )
        elif isinstance(device, DeviceBase):
            shown.append(_device(device, ledfx.devices.get(device.id)))
    return shown


def _device(device: DeviceBase, running: Device | None) -> Mapping[str, object]:
    about: dict[str, object] = {
        "device": device.name,
        "id": device.id,
        "type": None if running is None else Plain(running.type),
        "loaded": True,
        "hub": device.hub_id,
        "online": device.online,
        "contact": Plain(device.contact),
        "trouble": _trouble(device.trouble),
        "leds": device.pixel_count,
        "rows": device.rows,
        "columns": device.columns,
        "most_frames_per_second": device.frame_rate,
    }
    if isinstance(running, WLEDDevice) and running.last_answer is not None:
        info = running.last_answer.info
        about["wled"] = {
            "version": info.ver,
            "frames_per_second": info.leds.fps,
            "answered_s_ago": round(time.monotonic() - running.last_answer.at),
        }
    return about


async def _hubs(ledfx: "LedFxCore") -> list[Mapping[str, object]]:
    return [
        {
            "hub": hub.name,
            "id": hub.id,
            "type": Plain(hub.type),
            "online": hub.online,
            "needs_pairing": hub.needs_pairing,
            "trouble": _trouble(hub.trouble),
        }
        for hub in await list_hubs(ledfx)
    ]


async def _connections(ledfx: "LedFxCore", jobs: Jobs) -> list[Mapping[str, object]]:
    shown: list[Mapping[str, object]] = []
    for one in await list_integrations(ledfx, jobs):
        if isinstance(one, IntegrationNotLoaded):
            shown.append(
                {
                    "connection": one.name,
                    "id": one.id,
                    "type": one.type,
                    "loaded": False,
                }
            )
        elif isinstance(one, IntegrationBase):
            running = ledfx.integrations.get(one.id)
            shown.append(
                {
                    "connection": one.name,
                    "id": one.id,
                    "type": None if running is None else Plain(running.type),
                    "loaded": True,
                    "status": Plain(one.status),
                    "trouble": _trouble(one.trouble),
                }
            )
    return shown
