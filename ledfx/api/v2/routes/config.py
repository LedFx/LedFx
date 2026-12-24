"""v2 config: LedFx's own settings, and the config as a whole."""

from typing import TYPE_CHECKING, Annotated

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
    stored_silence_scene,
)
from ledfx.audio_inputs import AudioInput
from ledfx.configuration.jsonshape import as_dict
from ledfx.configuration.models import LedFxConfig
from ledfx.errors import Invalid, ensure_writable
from ledfx.settings import ConfigNotLoaded, ConfigNotWritten

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

router = Router(tag="config")


def _stored(ledfx: "LedFxCore") -> LedFxConfig:
    """The stored settings, with the id of the chosen audio input. A config from
    before the ids has only its name."""
    config = ledfx.settings.stored
    chosen = {"audio_device_id": ledfx.audio_service.chosen_input_id()}
    return config.model_copy(update={"audio": config.audio.model_copy(update=chosen)})


def _with_input_index(
    changes: dict[str, object], input_id: str | None, ledfx: "LedFxCore"
) -> tuple[dict[str, object], AudioInput | None]:
    """changes with the index of the audio input in place of its id, as
    Settings.update takes it, and the input found, whose name and id it stores:
    the list can change before it reads the index again."""
    audio = {**as_dict(changes["audio"])}
    del audio["audio_device_id"]
    found: AudioInput | None = None
    if input_id is None:
        audio["audio_device"] = None
    else:
        try:
            audio_input = ledfx.audio_service.input_by_id(
                input_id, loc=("body", "audio", "audio_device_id")
            )
        except Invalid:
            if input_id != ledfx.audio_service.chosen_input_id():
                raise
            # It is unplugged, and stays chosen.
        else:
            # Also when it is chosen already: LedFx then tries again to open an
            # input that failed.
            audio["audio_device"] = audio_input.index
            found = audio_input
    return {**changes, "audio": audio}, found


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
    return config_view(_stored(ledfx), key)


@router.patch("/config")
async def update_config(body: Partial[ConfigUpdate], ledfx: LedFxDep) -> ConfigUpdated:
    """Change some of LedFx's settings.

    Only the settings sent change; a section (audio, melbanks, silence_scene)
    keeps the ones that are not sent. An array replaces the stored one, and so does
    the action of silence_scene: send all of it.
    All or nothing: a 4xx means nothing changed. audio_device_id takes an id of
    GET /audio/devices, or null for the default input. An unknown one is a 422;
    the one that is chosen already can be sent while the input is unplugged.
    Sending it again also tries again to open an input that failed.

    LedFx never restarts by itself: restart_required says when a changed
    setting waits for a restart.
    """
    ensure_writable(ledfx)  # safe mode answers before a 422
    update = body.apply(StoredSettings.of(_stored(ledfx)), view=StoredSettings)
    changes = body.data
    if "silence_scene" in changes:
        silence_scene = stored_silence_scene(as_dict(changes["silence_scene"]))
        changes = {**changes, "silence_scene": silence_scene}
    audio_input = None
    if ("audio", "audio_device_id") in body.changed:
        changes, audio_input = _with_input_index(
            changes, update.audio.audio_device_id, ledfx
        )
    try:
        ledfx.settings.update(changes, audio_input=audio_input)
    except ValidationError as error:
        # A rule about several values, such as the two ends of a melbank. The
        # models of the body check each value on its own.
        raise validation_problem(validation_errors(error, ("body",))) from error
    return ConfigUpdated(
        config=config_view(_stored(ledfx)),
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
    too. A file that is not a LedFx config, by the names in it, is a 422, and
    changes nothing. A value that is not valid takes its default. Secrets the export left
    out come back for a device or integration that LedFx still has, with the
    same id, type and address; secrets_to_enter names the others.

    LedFx keeps its own host, allowed_origins, allowed_hosts and
    allow_null_origin: a file never lets anyone new reach LedFx.
    settings_kept names those in which the file differs; PATCH /config
    changes them. Only when config.json did not load does LedFx take the
    file's host, if it is a loopback address.

    LedFx takes the file's id, which GET /system shows, so on another computer it
    is the same LedFx to its clients. If the file has none, LedFx keeps its own.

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

    Devices, virtuals, scenes and everything else go. Only the id in GET /system
    stays. LedFx backs up the config it has. It also works in safe mode, and ends it.
    """
    await ledfx.settings.reset()
