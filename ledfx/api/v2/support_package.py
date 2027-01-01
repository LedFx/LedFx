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
from ledfx.api.v2.models.integrations import IntegrationBase
from ledfx.api.v2.models.trouble import Trouble
from ledfx.api.v2.problem_recording import ProblemRecorder
from ledfx.api.v2.recording import Recorder, record_for_a_while
from ledfx.api.v2.routes.devices import list_devices
from ledfx.api.v2.routes.integrations import list_integrations
from ledfx.api.v2.routes.virtuals import list_virtuals
from ledfx.devices.wled import WLEDDevice
from ledfx.effects import Effect
from ledfx.log_records import Named, VersionText
from ledfx.settings import ConfigNotLoaded
from ledfx.support_package import (
    Facts,
    Plain,
    SupportPackage,
    build,
    name_of,
)
from ledfx.support_package.recording import Recording
from ledfx.support_package.shipped import is_shipped

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

# What a package has of what LedFx did: what somebody recorded, and whether that still
# ran, or else whether it is recorded for it.
_Recorded = tuple[Recorder, bool] | bool
_A_FILE = Plain("LedFx was making a report file")
_NOTE_EVERY_S = 1.0
# By the jobs of the LedFx that makes them: each LedFx has its own.
_being_made: WeakKeyDictionary[Jobs, dict[_Recorded, asyncio.Task[SupportPackage]]] = (
    WeakKeyDictionary()
)


async def support_package(
    ledfx: "LedFxCore", jobs: Jobs, problem: ProblemRecorder, *, record: bool
) -> SupportPackage:
    """The support package of now. Who asks while one is being made gets that one.

    The work ends by itself when a client goes, as a thread can't be stopped. LedFx
    keeps nothing of it. Loop only."""
    recorder = problem.recorder
    recorded = record if recorder is None else (recorder, problem.is_running)
    being_made = _being_made.setdefault(jobs, {})
    task = being_made.get(recorded)
    if task is None:
        task = asyncio.create_task(_make(ledfx, jobs, problem, recorded))
        being_made[recorded] = task

        def forget(_done: asyncio.Task[SupportPackage]) -> None:
            del being_made[recorded]
            if not being_made:
                _being_made.pop(jobs, None)

        task.add_done_callback(forget)
    return await asyncio.shield(task)


async def _make(
    ledfx: "LedFxCore", jobs: Jobs, problem: ProblemRecorder, recorded: _Recorded
) -> SupportPackage:
    made = asyncio.create_task(_put_together(ledfx, jobs, recorded))
    # It takes lights some frames. Who records meanwhile should find that among the rest.
    while not made.done():
        if problem.recorder is not None:
            problem.recorder.note(_A_FILE)
        await asyncio.wait({made}, timeout=_NOTE_EVERY_S)
    return await made


async def _put_together(
    ledfx: "LedFxCore", jobs: Jobs, recorded: _Recorded
) -> SupportPackage:
    facts = await _facts(ledfx, jobs, recorded)
    return await asyncio.to_thread(build, ledfx.config_dir, facts)


async def _facts(ledfx: "LedFxCore", jobs: Jobs, recorded: _Recorded) -> Facts:
    recording: Recording | Exception | None = None
    try:
        if isinstance(recorded, tuple):
            recording = await recorded[0].recording()
        elif recorded:
            recording = await record_for_a_while(ledfx)
    except Exception as error:
        _LOGGER.exception("The support package has no recording")
        recording = error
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
                    "input": Named(known.full_name),
                    "kind": Plain(known.kind),
                    "chosen": known.id == sound.chosen_id,
                    "open": known.id == sound.active_id,
                    "there": known is not sound.missing,
                }
                for known in inputs
            ],
        },
        lights={
            "lights": await _or_why_not(lambda: _lights(ledfx)),
            "devices": await _or_why_not(lambda: _devices(ledfx)),
            "connections": await _or_why_not(lambda: _connections(ledfx, jobs)),
        },
        config=config,
        sound_inputs=[known.full_name for known in inputs],
        recording=recording,
    )


async def _or_why_not(
    ask: Callable[[], Awaitable[Sequence[Mapping[str, object]]]],
) -> object:
    """What ask tells. A LedFx in which something is broken still gives the rest."""
    try:
        return await ask()
    except Exception as error:
        _LOGGER.exception("A part of the support package is missing")
        return {"not_known": name_of(error)}


def _said_by(plugin: type | None, text: str) -> str:
    """A type or a key that a plugin gave, as LedFx's own if the plugin is."""
    is_ours = plugin is not None and is_shipped(plugin.__module__)
    return Plain(text) if is_ours else text


def _trouble(trouble: Trouble | None, plugin: type | None) -> dict[str, object]:
    if trouble is None:
        return {}
    told = trouble.message
    since = trouble.since.astimezone().replace(tzinfo=None)
    return {
        "trouble": Plain("without a key")
        if told is None
        else _said_by(plugin, told.key),
        "trouble_code": None if trouble.code is None else Plain(trouble.code),
        "trouble_since": Plain(since.isoformat(" ", "seconds")),
    }


async def _lights(ledfx: "LedFxCore") -> list[Mapping[str, object]]:
    shown: list[Mapping[str, object]] = []
    for light in await list_virtuals(ledfx):
        effect = getattr(light.effect, "type", None)
        shown.append(
            {
                "light": Named(light.id),
                "active": light.active,
                "effect": effect and _said_by(Effect.registry().get(effect), effect),
                "leds": light.led_count,
            }
        )
    return shown


async def _devices(ledfx: "LedFxCore") -> list[Mapping[str, object]]:
    shown: list[Mapping[str, object]] = []
    for device in await list_devices(ledfx):
        if not isinstance(device, DeviceBase):
            shown.append({"loaded": False})
            continue
        running = ledfx.devices.get(device.id)
        about: dict[str, object] = {
            "device": Named(device.id),
            "type": running and _said_by(type(running), running.type),
            "leds": device.pixel_count,
            "online": device.online,
            "contact": Plain(device.contact),
            **_trouble(device.trouble, None if running is None else type(running)),
        }
        if isinstance(running, WLEDDevice) and running.last_answer is not None:
            version = running.last_answer.info.ver
            about["wled_version"] = VersionText(version)
            about["wled_answered_s_ago"] = time.monotonic() - running.last_answer.at
        shown.append(about)
    return shown


async def _connections(ledfx: "LedFxCore", jobs: Jobs) -> list[Mapping[str, object]]:
    shown: list[Mapping[str, object]] = []
    for integration in await list_integrations(ledfx, jobs):
        running = ledfx.integrations.get(getattr(integration, "id", ""))
        if not isinstance(integration, IntegrationBase) or running is None:
            shown.append({"loaded": False})
            continue
        shown.append(
            {
                "connection": Named(integration.id),
                "type": _said_by(type(running), running.type),
                "active": integration.active,
                "status": Plain(integration.status),
                **_trouble(integration.trouble, type(running)),
            }
        )
    return shown
