"""v2 config: LedFx's own settings, and the config as a whole."""

from typing import Annotated

from pydantic import Field, ValidationError

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.partial import Partial
from ledfx.api.v2.core.problem import validation_errors, validation_problem
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.config import (
    SETTING_NAMES,
    Config,
    ConfigFile,
    ConfigImported,
    ConfigUpdate,
    ConfigUpdated,
    LeftOutSecrets,
    SettingName,
    StoredSettings,
    config_view,
)
from ledfx.errors import ensure_writable
from ledfx.settings import ConfigNotLoaded, ConfigNotWritten

router = Router(tag="config")


@router.get("/config")
async def get_config(
    ledfx: LedFxDep,
    key: Annotated[
        list[SettingName] | None, Field(max_length=len(SETTING_NAMES))
    ] = None,
) -> Config:
    """Get LedFx's own settings.

    With key, which can be repeated, only those settings: key=audio is the
    audio section. The settings are as they are stored. Devices, virtuals,
    scenes and the like have routes of their own.
    """
    return config_view(ledfx.settings.stored, key)


@router.patch("/config")
async def update_config(body: Partial[ConfigUpdate], ledfx: LedFxDep) -> ConfigUpdated:
    """Change some of LedFx's settings.

    Only the settings sent change; a section (audio, melbanks, silence_scene)
    keeps the ones that are not sent, and an array replaces the stored one.
    All or nothing: a 4xx means nothing changed. An audio_device that does not
    exist is a 422.

    LedFx never restarts by itself: restart_required says when a changed
    setting waits for a restart.
    """
    ensure_writable(ledfx)  # safe mode answers before a 422
    update = body.apply(StoredSettings.of(ledfx.settings.stored), view=StoredSettings)
    if ("audio", "audio_device") in body.changed and (
        (audio_device := update.audio.audio_device) is not None
    ):
        ledfx.audio_service.ensure_input_device(
            audio_device, loc=("body", "audio", "audio_device")
        )
    try:
        ledfx.settings.update(body.data)
    except ValidationError as error:
        # A rule about several values, such as the two ends of a melbank. The
        # models of the body check each value on its own.
        raise validation_problem(validation_errors(error, ("body",))) from error
    return ConfigUpdated(
        config=config_view(ledfx.settings.stored),
        restart_required=ledfx.settings.restart_required,
    )


@router.get("/config/export", errors=[ConfigNotLoaded])
async def export_config(ledfx: LedFxDep, include_secrets: bool = False) -> ConfigFile:
    """Export the whole config, to keep or to import again.

    Passwords, tokens and keys are left out: each device and integration that
    has one names it in secrets_left_out. An ip_address with a login in it
    becomes its host. include_secrets=true puts them in; keep such a file to
    yourself.

    LedFx refuses when config.json did not load: it runs on the default
    settings then, and the file would hold those.
    """
    return ConfigFile.model_validate(
        ledfx.settings.export(include_secrets=include_secrets)
    )


@router.post("/config/import", status=202, errors=[ConfigNotWritten])
async def import_config(body: ConfigFile, ledfx: LedFxDep) -> ConfigImported:
    """Replace the whole config with an exported one, and restart LedFx.

    LedFx backs up the config it has, and takes a file of an older version
    too. A value that is not valid takes its default. Secrets the export left
    out come back for a device or integration that LedFx still has, with the
    same id, type and address; secrets_to_enter names the others.

    LedFx keeps its own host, allowed_origins, allowed_hosts and
    allow_null_origin: a file never lets anyone new reach LedFx.
    settings_kept names those in which the file differs; PATCH /config
    changes them. Only when config.json did not load does LedFx take the
    file's host, if it is a loopback address.

    The file's integrations replace LedFx's, with the servers they connect
    to, such as an MQTT broker. Warn the user before importing a file from
    someone else.

    It also works in safe mode, and ends it.
    """
    imported = await ledfx.settings.import_config(
        body.model_extra, take_access_settings=False
    )
    return ConfigImported(
        secrets_to_enter=[LeftOutSecrets.of(e) for e in imported.secrets_to_enter],
        settings_kept=imported.settings_kept,
    )


@router.post("/config/reset", status=202, errors=[ConfigNotWritten])
async def reset_config(ledfx: LedFxDep) -> None:
    """Bring every setting back to its default, and restart LedFx.

    Devices, virtuals, scenes and everything else go. LedFx backs up the
    config it has. It also works in safe mode, and ends it.
    """
    await ledfx.settings.reset()
