"""LedFx's own settings, as v2 shows and changes them.

The models are made from the stored ones (ledfx/configuration/models.py) and
from PERMITTED_KEYS, so a new setting appears here by itself. wled_preferences
is left out: LedFx stores it, and nothing reads it. So are the
V1_ONLY_SETTINGS.
"""

from collections.abc import Callable, Collection, Mapping, Sequence
from typing import TYPE_CHECKING, Annotated, Literal, Self, cast

from annotated_types import Ge, Le, MaxLen, MinLen
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    create_model,
)
from pydantic.main import IncEx
from typing_extensions import TypedDict

from ledfx.api.v2.core.problem import LOC_WITHOUT_MODEL
from ledfx.api.v2.core.stored import validate_stored, validate_stored_dict
from ledfx.api.v2.models.plugins import strict_variant
from ledfx.configuration.fields import X_ENUM_SOURCE, InForms, SceneIdSetting
from ledfx.configuration.jsonshape import as_dict
from ledfx.configuration.models import (
    MIN_MELBANKS,
    AudioConfig,
    LedFxConfig,
    MelbankConfig,
    MelbankEnd,
    MelbanksConfig,
    SilenceSceneConfig,
)
from ledfx.configuration.permitted_keys import PERMITTED_KEYS
from ledfx.configuration.schema import V1_ONLY_SETTINGS, ConfigSection
from ledfx.effects.audio import known_tempo_method
from ledfx.left_out_secrets import SecretsToEnter, Section
from ledfx.settings import AccessSetting

_CLOSED = ConfigDict(extra="forbid", frozen=True)
_STRICT = ConfigDict(extra="forbid", strict=True, frozen=True)

# The settings that are objects of their own.
SECTIONS = ("audio", "melbanks", "silence_scene")
MAX_MELBANKS = 32
MAX_ALLOWED = 100
MAX_SECONDS = 86400
MAX_ID = 128
# Settings of the audio section that a client can change: those of v1, with the
# input's id in place of its index.
_AUDIO = (
    "audio_device_id",
    *(k for k in PERMITTED_KEYS["audio"] if k not in V1_ONLY_SETTINGS),
)
_CORE = tuple(k for k in PERMITTED_KEYS["core"] if k not in V1_ONLY_SETTINGS)
# scene_id and let_go of the stored silence_scene are one action in v2.
_SILENCE_SCENE = [
    k for k in PERMITTED_KEYS["silence_scene"] if k not in ("scene_id", "let_go")
]
# What v2 calls its other settings, where that differs from the stored name.
_SILENCE_SCENE_IN_V2 = {"timeout_seconds": "timeout_s"}
# Those that it can read and not change.
_READ_ONLY_AUDIO = ("audio_device_name", "sample_rate", "mic_rate", "fft_size")


def _with_only(
    model: type[BaseModel],
    name: str,
    names: Collection[str],
    *,
    instead: Mapping[str, object] | None = None,
    renamed: Mapping[str, str] | None = None,
) -> type[BaseModel]:
    """A strict, closed model called name, with only the fields of model that are
    in names. instead gives a field another type, and makes it required; it
    keeps its description. renamed gives a field another name."""
    fields: dict[str, tuple[object, object]] = {
        (renamed or {}).get(field, field): (info.annotation, info)
        for field, info in model.model_fields.items()
        if field in names
    }
    for field, kind in (instead or {}).items():
        stored = model.model_fields.get(field)
        described = stored is not None and stored.description
        fields[field] = (kind, Field(description=described) if described else ...)
    # create_model's overloads can't take fields built at runtime
    build = cast("Callable[..., type[BaseModel]]", create_model)
    return build(name, __config__=_STRICT, __module__=__name__, **fields)


def _update(
    model: type[BaseModel],
    name: str,
    names: Collection[str],
    *,
    limits: Mapping[str, Sequence[object]] | None = None,
    instead: Mapping[str, object] | None = None,
    renamed: Mapping[str, str] | None = None,
) -> type[BaseModel]:
    """_with_only for a request: it converts no value, and bounds each one."""
    strict = strict_variant(model, name, limits=limits)
    return _with_only(strict, name, names, instead=instead, renamed=renamed)


_AudioDeviceId = Annotated[
    Annotated[str, MinLen(1), MaxLen(MAX_ID)] | None,
    Field(json_schema_extra={X_ENUM_SOURCE: "audio_devices"}),
]


class ActivateScene(BaseModel):
    """Activate a scene. What ran before comes back with the sound."""

    model_config = _STRICT

    type: Literal["scene"]
    scene_id: Annotated[SceneIdSetting, InForms(title="Scene")]


class ActivateSceneBody(BaseModel):
    """Activate a scene. What ran before comes back with the sound."""

    model_config = _STRICT

    type: Literal["scene"]
    scene_id: Annotated[
        SceneIdSetting, MinLen(1), MaxLen(MAX_ID), InForms(title="Scene")
    ]


class GoDark(BaseModel):
    """Stop the effects, so that the lights go dark. What ran before comes back
    with the sound."""

    model_config = _STRICT

    type: Literal["dark"]


class LetGo(BaseModel):
    """Stop sending to the lights, so that a WLED or another program lights them.
    A light with no effect of its own goes dark. The effects go on, and show again
    with the sound."""

    model_config = _STRICT

    type: Literal["let_go"]


_ACTION = Field(discriminator="type", description="What LedFx does in silence.")
_ACTION_IN_FORMS = InForms(
    title="What to do",
    help="LedFx does it once the silence has lasted for the time you set.",
    labels={
        "scene": "Start a scene",
        "dark": "Make the lights dark",
        "let_go": "Let go of the lights",
    },
    choice_help={
        "let_go": "They show their own effects, or another program. The rest goes dark."
    },
)
_Action = Annotated[ActivateScene | GoDark | LetGo, _ACTION, _ACTION_IN_FORMS]
_ActionBody = Annotated[
    ActivateSceneBody | GoDark | LetGo, _ACTION, LOC_WITHOUT_MODEL, _ACTION_IN_FORMS
]
_Origin = Annotated[str, MinLen(1), MaxLen(2048)]
_HostName = Annotated[str, MinLen(1), MaxLen(255)]

if TYPE_CHECKING:

    class AudioSettingsUpdate(BaseModel):
        audio_device_id: str | None

    class MelbanksSettingsUpdate(BaseModel): ...

    class MelbankSettingsUpdate(BaseModel): ...

    class SilenceSceneSettings(BaseModel): ...

    class _ConfigFields(BaseModel):
        audio: AudioSettingsUpdate

    _StoredFields = _ConfigFields
    Config = dict[str, object]
    SettingName = str
else:
    # ---- what a request may change ----

    MelbankSettingsUpdate = strict_variant(MelbankConfig, "MelbankSettingsUpdate")

    class MelbankEntryUpdate(BaseModel):
        """One melbank of melbank_collection."""

        model_config = _STRICT

        id: Annotated[str, MinLen(1), MaxLen(MAX_ID)]
        config: MelbankSettingsUpdate

    AudioSettingsUpdate = _update(
        AudioConfig,
        "AudioSettingsUpdate",
        _AUDIO,
        limits={
            "tempo_method": (
                MinLen(1),
                MaxLen(64),
                AfterValidator(known_tempo_method),
            )
        },
        instead={"audio_device_id": _AudioDeviceId},
    )
    MelbanksSettingsUpdate = _update(
        MelbanksConfig,
        "MelbanksSettingsUpdate",
        PERMITTED_KEYS["melbanks"],
        instead={
            # A list: of a tuple with one bad item, pydantic also says that it
            # is too short.
            "max_frequencies": Annotated[
                list[MelbankEnd], MinLen(MIN_MELBANKS), MaxLen(MAX_MELBANKS)
            ]
        },
    )
    SilenceSceneSettingsUpdate = _update(
        SilenceSceneConfig,
        "SilenceSceneSettingsUpdate",
        _SILENCE_SCENE,
        limits={"timeout_seconds": (Le(MAX_SECONDS),)},
        instead={"action": _ActionBody},
        renamed=_SILENCE_SCENE_IN_V2,
    )
    _PORT = (Ge(1), Le(65535))
    _ConfigFields = _update(
        LedFxConfig,
        "ConfigFields",
        _CORE,
        limits={"host": (MinLen(1), MaxLen(255)), "port": _PORT, "port_s": _PORT},
        instead={
            "melbank_collection": Annotated[
                list[MelbankEntryUpdate], MaxLen(MAX_MELBANKS)
            ],
            "allowed_origins": Annotated[list[_Origin], MaxLen(MAX_ALLOWED)],
            "allowed_hosts": Annotated[list[_HostName], MaxLen(MAX_ALLOWED)],
            "audio": AudioSettingsUpdate,
            "melbanks": MelbanksSettingsUpdate,
            "silence_scene": SilenceSceneSettingsUpdate,
        },
    )

    # ---- what a response shows: any value that can be stored ----

    class MelbankEntry(BaseModel):
        """One melbank of melbank_collection."""

        model_config = _STRICT

        id: str
        config: _with_only(MelbankConfig, "MelbankSettings", MelbankConfig.model_fields)

    AudioSettings = _with_only(
        AudioConfig, "AudioSettings", (*_AUDIO, *_READ_ONLY_AUDIO)
    )
    SilenceSceneSettings = _with_only(
        SilenceSceneConfig,
        "SilenceSceneSettings",
        _SILENCE_SCENE,
        instead={"action": _Action},
        renamed=_SILENCE_SCENE_IN_V2,
    )
    _SECTION_VIEWS = {
        "audio": AudioSettings,
        "melbanks": _with_only(
            MelbanksConfig, "MelbanksSettings", PERMITTED_KEYS["melbanks"]
        ),
        "silence_scene": SilenceSceneSettings,
    }
    _ConfigView = _with_only(
        LedFxConfig,
        "ConfigView",
        _CORE,
        instead={"melbank_collection": list[MelbankEntry], **_SECTION_VIEWS},
    )
    _StoredFields = _with_only(
        _ConfigView,
        "StoredFields",
        _ConfigView.model_fields,
        instead={"audio": _with_only(AudioSettings, "StoredAudioSettings", _AUDIO)},
    )
    SettingName = Literal[tuple(_ConfigView.model_fields)]
    Config = TypedDict(
        "Config",
        {
            name: Annotated[
                info.annotation,
                *info.metadata,
                Field(title=info.title, description=info.description),
            ]
            for name, info in _ConfigView.model_fields.items()
        },
        total=False,
    )


class ConfigUpdate(_ConfigFields):
    """PATCH /config (as Partial[ConfigUpdate]): any of these settings."""


# What PATCH /config takes, by the section whose form shows it (GET /schemas).
CHANGEABLE: Mapping[ConfigSection, Collection[str]] = {
    "audio": AudioSettingsUpdate.model_fields,
    "melbanks": MelbanksSettingsUpdate.model_fields,
    "melbank_collection": MelbankSettingsUpdate.model_fields,
    "wled_preferences": (),
    "virtuals": (),  # PATCH /virtuals/{virtual_id} changes these
    "core": ConfigUpdate.model_fields,
}


class StoredSettings(_StoredFields):
    """ConfigUpdate without the bounds of a request: what a PATCH is applied
    to, and checked against for the settings it does not change."""

    @classmethod
    def of(cls, config: LedFxConfig) -> Self:
        return validate_stored(cls, _shown(config, _included(cls.model_fields)), {})


# The settings of the models that can hold more than v2 shows.
_SHOWN: Mapping[str, IncEx | bool] = {
    **{section: set(PERMITTED_KEYS[section]) for section in SECTIONS},
    "audio": set(_AUDIO),
    "melbank_collection": {
        "__all__": {"id": True, "config": set(MelbankConfig.model_fields)}
    },
}


def _included(names: Collection[str]) -> dict[str, IncEx | bool]:
    """What model_dump takes for the settings in names."""
    return {name: _SHOWN.get(name, True) for name in names}


def _shown(config: LedFxConfig, include: IncEx) -> dict[str, object]:
    """The settings in include, as v2 shows them."""
    shown: dict[str, object] = config.model_dump(mode="json", include=include)
    if "silence_scene" in shown:
        shown["silence_scene"] = silence_scene_view(config.silence_scene)
    return shown


def silence_scene_view(stored: SilenceSceneConfig) -> dict[str, object]:
    """The stored settings by their v2 names, with scene_id and let_go as one
    action."""
    action: dict[str, object] = {"type": stored.action}
    if stored.action == "scene":
        action["scene_id"] = stored.scene_id
    shown = stored.model_dump(mode="json", include=set(_SILENCE_SCENE))
    return {
        **{
            _SILENCE_SCENE_IN_V2.get(name, name): value for name, value in shown.items()
        },
        "action": action,
    }


def stored_silence_scene(sent: Mapping[str, object]) -> dict[str, object]:
    """What a PATCH sends of silence_scene, as Settings.update takes it."""
    stored_names = {shown: stored for stored, shown in _SILENCE_SCENE_IN_V2.items()}
    settings = {
        stored_names.get(name, name): value
        for name, value in sent.items()
        if name != "action"
    }
    if "action" not in sent:
        return settings
    action = as_dict(sent["action"])
    return {
        **settings,
        "scene_id": action.get("scene_id"),
        "let_go": action["type"] == "let_go",
    }


def config_view(config: LedFxConfig, keys: Collection[str] | None = None) -> Config:
    """The settings in keys (default: all of them) as they are stored."""
    names = SETTING_NAMES if keys is None else keys
    include = _included(names)
    if "audio" in names:
        include["audio"] = {*_AUDIO, *_READ_ONLY_AUDIO}
    return validate_stored_dict(_CONFIG, _shown(config, include))


SETTING_NAMES = (*SECTIONS, *_CORE)
_CONFIG = TypeAdapter[Config](Config)


class ConfigUpdated(BaseModel):
    """The settings after a change."""

    model_config = _CLOSED

    config: Config
    restart_required: bool = Field(
        description="Whether a setting, changed now or before, waits for a restart of"
        " LedFx to take effect"
    )


class ConfigFile(BaseModel):
    """A whole config: LedFx's settings, devices, virtuals, scenes and so on, in
    the format of the version that exported it. Import it as it is."""

    model_config = ConfigDict(extra="allow", frozen=True)


class LeftOutSecrets(BaseModel):
    """A device, integration or Sendspin server that needs its secrets entered
    again. A Sendspin server's type is "sendspin"."""

    model_config = _CLOSED

    section: Section
    id: str
    type: str
    settings: list[str] = Field(
        description="The settings to enter, such as password", min_length=1
    )

    @classmethod
    def of(cls, to_enter: SecretsToEnter) -> Self:
        return cls(
            section=to_enter.section,
            id=to_enter.id,
            type=to_enter.type,
            settings=list(to_enter.settings),
        )


class ConfigImported(BaseModel):
    """What an import could not bring back, and what it did not take."""

    model_config = _CLOSED

    secrets_to_enter: list[LeftOutSecrets] = Field(
        description="Secrets the file left out and LedFx no longer has"
    )
    settings_kept: list[AccessSetting] = Field(
        description="The settings that decide who may reach LedFx, where the file "
        "differs from what LedFx has: it kept its own"
    )
