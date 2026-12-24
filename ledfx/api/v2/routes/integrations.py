"""v2 integrations: list, add, read, change and delete."""

from functools import partial

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.jobs import Jobs, JobsDep
from ledfx.api.v2.core.partial import Partial
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.ids import DeviceIdParam, IntegrationIdParam
from ledfx.api.v2.models.integrations import (
    Integration,
    IntegrationCreate,
    IntegrationNotLoaded,
    IntegrationUpdate,
    WledEffectUpdate,
    shown_integration,
)
from ledfx.api.v2.models.jobs import Job
from ledfx.api.v2.models.music_assistant import Speaker
from ledfx.api.v2.models.plugins import (
    check_secrets_came_along,
    checked_change,
    checked_new_config,
    plugin_checks_config,
    registered_variant,
)
from ledfx.core import LedFxCore
from ledfx.errors import Conflict, Invalid, NotReady, ensure_writable
from ledfx.events import Resource
from ledfx.integrations import Integration as IntegrationObject
from ledfx.integrations.dmx_input import DMXInput
from ledfx.integrations.music_assistant import MusicAssistant
from ledfx.integrations.wled_audio_sync import WledAudioSync
from ledfx.messages import Message, Sentence
from ledfx.wled_effects import WledEffects

router = Router(tag="integrations")

_BEING_SET_UP = Sentence(
    "wled_being_set_up",
    "LedFx is setting up this WLED already. Try again once that has ended.",
)


def _shown(ledfx: LedFxCore, jobs: Jobs, integration: IntegrationObject) -> Integration:
    ledfx.derived_changes.look_at(Resource.INTEGRATION)  # it shows lit_by_ledfx
    return shown_integration(integration, partial(jobs.latest, "set-up-wled"))


@router.get("/integrations")
async def list_integrations(ledfx: LedFxDep, jobs: JobsDep) -> list[Integration]:
    """List the integrations.

    Those that LedFx could not load come last, with available: false.
    """
    ledfx.derived_changes.look_at(Resource.INTEGRATION)  # they show lit_by_ledfx
    return [
        *(
            shown_integration(integration, partial(jobs.latest, "set-up-wled"))
            for integration in ledfx.integrations.values()
        ),
        *(IntegrationNotLoaded.of(entry) for entry in ledfx.integrations.not_loaded()),
    ]


@router.post("/integrations", status=201)
async def create_integration(
    body: IntegrationCreate, ledfx: LedFxDep, jobs: JobsDep
) -> Integration:
    """Add an integration, switched on or off as active says.

    The answer does not wait for its connection: the status of one that is
    switched on is then connecting, and later connected or failed. A name another
    integration has, ignoring case and surrounding spaces, is a 409.
    """
    ensure_writable(ledfx)  # safe mode answers before a 422
    variant = registered_variant("integration", body.type)
    config = checked_new_config(variant, body.config)
    with plugin_checks_config():
        integration = ledfx.integrations.add(body.type, config)
    if body.active:
        await ledfx.integrations.set_active(integration.id, True)
    return _shown(ledfx, jobs, integration)


@router.get("/integrations/{integration_id}")
async def get_integration(
    integration_id: IntegrationIdParam, ledfx: LedFxDep, jobs: JobsDep
) -> Integration:
    """Get an integration."""
    for entry in ledfx.integrations.not_loaded():
        if entry.id == integration_id:
            return IntegrationNotLoaded.of(entry)
    return _shown(ledfx, jobs, ledfx.integrations.get_or_raise(integration_id))


@router.get("/integrations/{integration_id}/speakers", errors=[Conflict])
async def list_speakers(
    integration_id: IntegrationIdParam, ledfx: LedFxDep
) -> list[Speaker]:
    """List the speakers of a Music Assistant server, by name.

    For the integration's setting speaker. Read them when a person chooses one: there
    is no notice when they change. A 409 when the integration is not connected. An
    integration of another type has none: a 404.
    """
    integration = ledfx.integrations.loaded_of_type(integration_id, MusicAssistant)
    return [Speaker.of(player) for player in integration.speakers()]


@router.patch("/integrations/{integration_id}")
async def update_integration(
    integration_id: IntegrationIdParam,
    body: Partial[IntegrationUpdate],
    ledfx: LedFxDep,
    jobs: JobsDep,
) -> Integration:
    """Change some of an integration's settings, switch it on or off, or pause DMX.

    Only what is sent changes, all or nothing. The settings are checked against
    the integration's type; one the change leaves alone is kept even if it lies
    outside the bounds v2 accepts in a request. A secret that is not sent keeps
    its value; null clears it. A stored secret goes only to the address it was
    entered for: with another ip_address or port, or with tls switched off, send
    it too, or null. Without it, the answer is a 422. A change of settings closes
    the connection of one that is on, and opens it again with the new ones. The
    answer does not wait for the connection: its status is then connecting.

    dmx_paused lets go of the lights of a DMX input, which goes on listening. For
    an integration of another type it is a 422.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    integration = ledfx.integrations.get_or_raise(integration_id)
    is_dmx_input = isinstance(integration, DMXInput)
    update = body.apply(
        IntegrationUpdate(
            config={},
            active=integration.active,
            dmx_paused=is_dmx_input and integration.paused,
        )
    )
    active = update.active if ("active",) in body.changed else None
    sets_the_pause = ("dmx_paused",) in body.changed
    if sets_the_pause and not is_dmx_input:
        raise Invalid(
            Message("integration_not_pausable", "Only a DMX input can be paused"),
            loc=("body", "dmx_paused"),
        )
    if update.config:
        variant = registered_variant("integration", integration.type)
        changes = checked_change(variant, integration.config, update.config)
        check_secrets_came_along(integration.config, changes)
        with plugin_checks_config():
            integration = await ledfx.integrations.update(
                integration_id,
                {**integration.config.as_dict(), **changes},
                active=active,
            )
    elif active is not None:
        await ledfx.integrations.set_active(integration_id, active)
    if sets_the_pause:
        # New settings made another object of it.
        dmx_input = ledfx.integrations.get_of_type(integration_id, DMXInput)
        dmx_input.set_paused(update.dmx_paused)
    return _shown(ledfx, jobs, integration)


@router.delete("/integrations/{integration_id}", status=204)
async def delete_integration(
    integration_id: IntegrationIdParam, ledfx: LedFxDep
) -> None:
    """Delete an integration, and what it keeps: song triggers, event listeners.

    One that is on closes its connection first.
    """
    await ledfx.integrations.remove(integration_id)


@router.post(
    "/integrations/{integration_id}/devices/{device_id}/set-up",
    status=202,
    errors=[Conflict],
)
async def set_up_wled(
    integration_id: IntegrationIdParam,
    device_id: DeviceIdParam,
    ledfx: LedFxDep,
    jobs: JobsDep,
) -> Job:
    """Set up a WLED for the sound that Sound for WLED sends.

    Only when a person asks for it, after they have seen the device's changes in GET
    /integrations/{integration_id}. LedFx writes those to the WLED and restarts it, and
    keeps all its other settings. The WLED then shows what it shows after being switched
    on: an effect or a color that nobody saved in it is gone. Say so before the press.

    Answers at once with a job; read it with GET /jobs/{job_id}. It often takes about 20
    seconds, but some WLEDs need minutes to get back into their Wi-Fi. The job waits up
    to 10 minutes for that, and the device's state is restarting meanwhile. Its result
    has what changed, and in also_changed each other setting that is not as it was. A
    job that failed says why in problem. Either LedFx changed nothing: the WLED does not
    answer, or can't be set up without changing something else (see the device's states
    unknown_settings, cannot_set_up and locked). Or it sent the settings and can't tell
    that they are in use, for one because the WLED did not come back. The device's state
    is right by itself once the WLED answers.

    While the job runs, another request for the same WLED gets the same job. One from
    another integration, or after a change of this one's settings, is a 409. A device
    that is not chosen is a 404. While the integration is off, or has not looked at the
    WLED yet, it is a 409.
    """
    integration = ledfx.integrations.loaded_of_type(integration_id, WledAudioSync)
    integration.check_can_set_up(device_id)
    running = jobs.running("set-up-wled", device_id)
    if running is None:
        return jobs.start(
            "set-up-wled",
            integration.set_up_wled(device_id),
            target=device_id,
            asked_by=integration,
        )
    if not jobs.was_asked_by(running, integration):
        raise Conflict(_BEING_SET_UP())
    return running


def _refuse_while_set_up(jobs: Jobs, device_id: str) -> None:
    """Whichever integration does it: the restart would end what a person chooses."""
    if jobs.running("set-up-wled", device_id) is not None:
        raise Conflict(_BEING_SET_UP())


@router.get(
    "/integrations/{integration_id}/devices/{device_id}/wled-effect",
    errors=[Conflict, NotReady],
)
async def get_wled_effect(
    integration_id: IntegrationIdParam,
    device_id: DeviceIdParam,
    ledfx: LedFxDep,
    jobs: JobsDep,
) -> WledEffects:
    """Get what each segment of a WLED shows by itself, and the effects to choose from.

    For a WLED that Sound for WLED sends to: one that is not chosen is a 404. LedFx asks
    the WLED anew each time, also while the integration is off, so ask when a person
    opens the list and not again and again. While LedFx lights the WLED (lit_by_ledfx) it
    shows none of them.

    A WLED that does not answer is a 503. While LedFx sets it up, or when LedFx doesn't
    know its version, it is a 409: the effect is then chosen in the WLED itself.
    """
    integration = ledfx.integrations.loaded_of_type(integration_id, WledAudioSync)
    _refuse_while_set_up(jobs, device_id)
    return await integration.wled_effects(device_id)


@router.patch(
    "/integrations/{integration_id}/devices/{device_id}/wled-effect",
    errors=[Conflict, NotReady],
)
async def update_wled_effect(
    integration_id: IntegrationIdParam,
    device_id: DeviceIdParam,
    body: WledEffectUpdate,
    ledfx: LedFxDep,
    jobs: JobsDep,
) -> WledEffects:
    """Choose the effect that a segment of a WLED draws itself.

    Only when a person asks for it. As in WLED, the effect comes with its own speed,
    intensity and other settings, and with its own palette if it has one: the segment
    loses those that it had. If it shows this effect already, it keeps them. Its colors
    stay, and so do the other segments, the brightness, and what is switched on or off.

    A playlist that runs in the WLED ends (runs_playlist), and the WLED no longer counts
    as showing its preset, as when the effect is chosen in the WLED. The WLED doesn't save
    the effect: after a restart it shows what it is set to show then. It doesn't pass this
    change on to other WLEDs, but its next change of its own, of the brightness for
    example, brings the effect to those that follow its effects.

    Answers as the GET, with what the WLED shows afterwards. A segment or an effect
    that it doesn't have is a 422. It refuses as the GET does. If the WLED shows another
    effect afterwards, as when somebody else chose one at the same time, that is a 409.
    After a 503 the effect can have changed all the same, when only the WLED's answer got
    lost: read it again.
    """
    integration = ledfx.integrations.loaded_of_type(integration_id, WledAudioSync)
    _refuse_while_set_up(jobs, device_id)
    return await integration.choose_wled_effect(
        device_id, segment_id=body.segment_id, wled_effect_id=body.wled_effect_id
    )
