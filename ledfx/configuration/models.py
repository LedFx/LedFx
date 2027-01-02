"""pydantic models for LedFx configuration."""

import logging
import operator
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Annotated, Literal, NamedTuple, Protocol, TypeVar

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    JsonValue,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic.fields import ComputedFieldInfo, FieldInfo
from pydantic.json_schema import JsonDict
from pydantic_core import PydanticCustomError
from typing_extensions import override

from ledfx.color import validate_color, validate_gradient
from ledfx.configuration.fields import (
    ADVANCED,
    HIDDEN,
    RUNTIME_CONTEXT,
    X_ENUM_SOURCE,
    X_LEGACY,
    X_LEGACY_SOURCE,
    X_OMIT_DEFAULT,
    X_READONLY,
    X_REQUIRED,
    X_RESTART,
    AudioDeviceIndex,
    CoercedFloat,
    CoercedInt,
    ColorValue,
    DeviceId,
    DeviceIdSetting,
    GradientValue,
    InForms,
    IPv4,
    JsonExtra,
    OneOf,
    PlaylistId,
    PlaylistIdSetting,
    SceneId,
    SceneIdSetting,
    Secret,
    VirtualId,
    VirtualIdSetting,
    coerce,
)
from ledfx.configuration.lenient import MALFORMED_ENTRY
from ledfx.errors import Invalid, told_in
from ledfx.ids import IdKind, is_id
from ledfx.messages import BadValue, Message, Sentence
from ledfx.snapcast.config import (
    DEFAULT_CLIENT_NAME,
    DEFAULT_PORT,
    checked_client_name,
    checked_host,
)
from ledfx.utils import MadeTitle, generate_title

_LOGGER = logging.getLogger(__name__)

# JSON Schema readOnly: the UI shows the value but must not edit it. What the API
# accepts is PERMITTED_KEYS (permitted_keys.py), per section.
_RO: JsonDict = {X_READONLY: True}


def _field_title(name: str, _info: FieldInfo | ComputedFieldInfo) -> str:
    return MadeTitle(generate_title(name))


def _is_none(value: object) -> bool:
    return value is None


def omits_default(info: FieldInfo) -> bool:
    """True for fields that were voluptuous Optional keys without a default."""
    extra = info.json_schema_extra
    return isinstance(extra, dict) and bool(extra.get(X_OMIT_DEFAULT))


class LedFxModel(BaseModel):
    """Base for every config model. Subclasses may override ``extra``."""

    model_config = ConfigDict(
        extra="forbid",
        validate_assignment=True,
        validate_default=True,
        field_title_generator=_field_title,
    )

    @classmethod
    @override
    def __pydantic_init_subclass__(cls, **kwargs: object) -> None:
        # Fields marked X_OMIT_DEFAULT are left out of every dump while None,
        # unless the field sets its own exclude_if.
        # exclude_if, unlike a wrap model_serializer, keeps the
        # serialization-mode JSON Schema real instead of {}.
        super().__pydantic_init_subclass__(**kwargs)
        marked = [
            info
            for info in cls.__pydantic_fields__.values()
            if omits_default(info) and info.exclude_if is None
        ]
        for info in marked:
            info.exclude_if = _is_none
        # An incomplete class (deferred, or a forward reference still to
        # resolve) picks the new exclude_if up on its first real build.
        if marked and cls.__pydantic_complete__:
            cls.model_rebuild(force=True)


# No return annotation on purpose: pydantic's model_dump() type is kept, so the
# legacy dict sites (audio_devices.py, config.py, playlists.py) read values as
# untyped, as they did voluptuous output. Typing it needs those sites to read
# typed models instead.
def validate_dict(model: type[BaseModel], data: object, *, runtime: bool = False):
    """Validate data (any mapping; anything else is a ValidationError) and
    return a plain dict shaped like voluptuous output."""
    context = RUNTIME_CONTEXT if runtime else None
    return model.model_validate(data, context=context).model_dump()


M = TypeVar("M", bound=BaseModel)


def replace_model(model: M, **changes: object) -> M:
    """A validated copy of model with changes applied: how a frozen model
    changes. Callers swap the copy in whole, so readers never see half of it."""
    return model.model_validate({**model.model_dump(), **changes})


def _transition_modes() -> list[str]:
    from ledfx.transitions import Transitions

    return list(Transitions)


class AudioInputConfig(LedFxModel):
    model_config = ConfigDict(extra="allow")

    sample_rate: Annotated[
        int,
        InForms(
            title="Analyses per second",
            help="How many times a second LedFx analyzes the sound.",
        ),
    ] = Field(60, json_schema_extra=_RO)
    # Nothing uses it: LedFx hears at MIC_RATE.
    mic_rate: Annotated[int, HIDDEN] = Field(44100, json_schema_extra=_RO)
    fft_size: Annotated[
        int,
        InForms(
            title="FFT size",
            help="How many samples of the sound each analysis looks at.",
        ),
    ] = Field(4096, json_schema_extra=_RO)
    min_volume: Annotated[
        CoercedFloat,
        InForms(
            title="Loudest sound that counts as silence",
            help="Raise it if the lights move while no music is playing. Lower it if "
            "they stand still while the music is quiet.",
            percent_of=1,
        ),
    ] = Field(0.2, ge=0.0, le=1.0)
    audio_device: AudioDeviceIndex = None
    audio_device_name: str = Field("", json_schema_extra=_RO)
    # Which of the inputs with that name (ledfx/audio_inputs.py). None in a
    # config from before the ids. v1 doesn't show it (V2_ONLY_SETTINGS).
    audio_device_id: str | None = Field(
        None,
        title="Audio input",
        description="Where LedFx listens to the music. If none is chosen, it uses the "
        "computer's default input.",
        json_schema_extra={
            X_ENUM_SOURCE: "audio_devices",
            X_LEGACY: {"omit": True},
        },
    )
    delay_ms: Annotated[
        CoercedInt,
        InForms(
            title="Delay of the lights (ms)",
            help="Raise it if the lights are ahead of the music, as often happens with "
            "Bluetooth speakers. 1000 is one second.",
        ),
    ] = Field(
        0,
        ge=0,
        le=5000,
        description="Add a delay to LedFx's output to sync with your audio. Useful for Bluetooth devices which typically have a short audio lag.",
    )


# Pitch methods LedFx no longer offers. Measured on 2026-12-17 (aubio-ledfx at
# LedFx's 30 kHz, 4096/500), schmitt and specacf found the right pitch on 53%
# and 48% of voiced frames of solo instruments (yinfft 89%), and on 13% and 3%
# of a trumpet over drums and bass. Saved configs that use them load as yinfft.
_RETIRED_PITCH_METHODS = frozenset({"schmitt", "specacf"})


def _retire_pitch_method(value: object) -> object:
    if isinstance(value, str) and value in _RETIRED_PITCH_METHODS:
        _LOGGER.warning(
            "Pitch method %r is no longer offered: using yinfft instead.", value
        )
        return "yinfft"
    return value


# On 611 clips of all kinds of music (2026-12-29), beatnn found the beat clearly better
# than "default" on 191 and clearly worse on 43. v1 is frozen, so its schema goes on
# with "default", which is what a config of this version has that leaves the setting out.
TEMPO_METHOD_OF_A_NEW_CONFIG = "beatnn"


class AudioAnalysisConfig(LedFxModel):
    model_config = ConfigDict(extra="allow")

    # aubio's mcomb and fcomb are not offered either. They do not crash (they
    # ran clean under ASan, 2026-12-17), but they are untested for LedFx.
    pitch_method: Annotated[
        Literal["yinfft", "yin", "yinfast", "pyinfft"],
        BeforeValidator(_retire_pitch_method),
        InForms(
            title="How to find the note",
            help="For effects that show the note being played. pyinfft is steady, but "
            "takes a moment to follow a big jump in the melody. yinfft follows at "
            "once, but jumps around more.",
            advanced=True,
        ),
    ] = Field(
        # The default since 2026-12-18: on 14 annotated recordings (MDB-stem-
        # synth, vocadito) at LedFx's settings it matched yinfft's raw pitch
        # accuracy, called a pitch on half as many unvoiced frames and jumped
        # between notes half as often, so Pitch Spectrum showed the right
        # note (within a semitone) on 88% of frames, against 75% with yinfft.
        "pyinfft",
        description=(
            "Method to detect pitch. pyinfft is the steadier, smoothed choice "
            "for music: it jumps between notes far less often, but takes a "
            "few hundred milliseconds to follow a leap of an octave or more. "
            "yinfft follows leaps at once, but jumps between notes more often "
            "and reports a pitch for many frames with no note in them."
        ),
    )
    # API v1 offers TEMPO_METHODS (ledfx/effects/audio.py). The type
    # stays str: a saved config may name any other aubio method, or one that
    # aubio-ledfx no longer has. aubio raises RuntimeError for a method it does
    # not know; AudioAnalysisSource logs it and falls back to "default".
    tempo_method: Annotated[
        str,
        Field(examples=["default", "beatnn"]),
        JsonExtra({X_LEGACY_SOURCE: "tempo_methods"}),
        InForms(
            title="How to find the beat",
            help="Try another one if the lights miss the beat.",
            examples=["beatnn", "livebeat", "default"],
            labels={
                "beatnn": "With a small neural network (beatnn)",
                "livebeat": "With a larger neural network (Beat This! Live)",
                "default": "As in LedFx 2",
            },
            choice_help={
                "beatnn": "Best for dance music, and good for most other music.",
                "livebeat": "Better for rock, pop, jazz and classical. Uses a bit more "
                "of your computer.",
                "default": "Worth a try if the other two miss the beat.",
            },
            default=TEMPO_METHOD_OF_A_NEW_CONFIG,
            advanced=True,
        ),
    ] = Field(
        "default",
        description=(
            "How beats are found. default: aubio's beat tracker. beatnn: the "
            "same tracker led by a small neural network, better on most music "
            "but worse on some songs."
        ),
    )
    onset_method: Annotated[
        Literal[
            "energy",
            "hfc",
            "complex",
            "phase",
            "wphase",
            "specdiff",
            "kl",
            "mkl",
            "specflux",
            "superflux",
        ],
        InForms(
            title="How to find a new sound",
            help="For effects that react to each drum or note. hfc is right for most "
            "music. superflux is a little faster, but misses more when a lot is "
            "playing at once. wphase finds many sounds, but also reacts again and "
            "again while a long chord is held.",
            advanced=True,
        ),
    ] = Field(
        "hfc",
        description=(
            "Method used to detect onsets. superflux reports onsets sooner "
            "than hfc but misses more of them in full mixes; for faster onsets "
            "on most music, use hfc (with onset_low_latency on or auto)."
        ),
    )
    # A choice, not a bool: "auto" follows the method, as aubio chooses, which a
    # switch in the settings UI could not show.
    onset_low_latency: Annotated[
        Literal["auto", "on", "off"],
        InForms(
            title="Faster onsets",
            help="Reports each onset 40 to 60 ms sooner, without waiting to confirm it.",
            labels={"auto": "Automatic", "on": "On", "off": "Off"},
            choice_help={"auto": "For each method that benefits from it."},
            advanced=True,
        ),
    ] = Field(
        "auto",
        description=(
            "Report each onset on the frame of its peak instead of waiting to "
            "confirm it: 40-60 ms sooner. auto: on for each method that gains "
            "from it."
        ),
    )
    pitch_tolerance: Annotated[
        CoercedFloat,
        InForms(
            title="Tolerance of the note",
            help="Higher counts a sound as a note sooner, even a less clear one. Has "
            "no effect with pyinfft.",
            advanced=True,
        ),
    ] = Field(
        0.8,
        ge=0.0,
        le=2,
        description="Pitch detection tolerance. Has no effect with pyinfft.",
    )
    # aubio's tempo tracker prefers tempos near a centre (120 bpm by default)
    # and can read music far from it at double or half speed. TEMPO_RANGE_BPM
    # in ledfx/effects/audio.py maps each choice to the centre it sets.
    tempo_range: Annotated[
        Literal["auto", "slow", "house", "fast", "custom"],
        InForms(
            help="So that the beat is found at the right speed, not at double or half of it.",
            labels={
                "auto": "Automatic",
                "slow": "Slow (90 bpm)",
                "house": "House (128 bpm)",
                "fast": "Fast (170 bpm)",
                "custom": "My own",
            },
            choice_help={
                "auto": "Around 120 bpm.",
                "slow": "Hip-hop, R&B, downtempo.",
                "house": "Techno, too.",
                "fast": "Drum and bass.",
                "custom": "Around the beats per minute you set.",
            },
            advanced=True,
        ),
    ] = Field(
        "auto",
        description=(
            "Tempo range of the music, so the beat is found at the right speed "
            "rather than at double or half speed. auto: aubio's default "
            "preference, centred on 120 bpm. slow: 90 bpm (hip-hop, R&B, "
            "downtempo). house: 128 bpm (house, techno). fast: 170 bpm (drum "
            "and bass; pick it if drum and bass flashes at half speed on "
            "auto). custom: centred on tempo_bpm."
        ),
    )
    tempo_bpm: Annotated[
        CoercedInt,
        InForms(
            title="Beats per minute",
            help="The speed to look for the beat at. Only when Tempo range is My own.",
            advanced=True,
        ),
    ] = Field(
        120,
        ge=50,
        le=220,
        description="Centre of the tempo range, in bpm, when tempo_range is custom.",
    )
    # A choice, not a bool: more sources may follow, and the settings card
    # can label each one.
    beat_oscillator_source: Annotated[
        Literal["beats", "phase"],
        InForms(
            title="Beat effects follow",
            labels={"beats": "Each beat", "phase": "The beat phase"},
            help="How LedFx tells the time between beats.",
            choice_help={
                "beats": "Starts exactly when the tempo tracker reports it.",
                "phase": "Closer to the music, but may be half a beat off for a while after a drum fill.",
            },
            advanced=True,
        ),
    ] = Field(
        "beats",
        description=(
            "What moves the beat and bar oscillators that beat effects follow. "
            "beats: counts each beat the tempo tracker reports and runs on at "
            "the last tempo between them. phase: aubio's beat phase, updated "
            "every audio frame, which follows the music more closely between "
            "beats, but no longer starts each beat exactly when the tracker "
            "reports it, and after a drum fill can sit half a beat off for a "
            "few beats."
        ),
    )
    beat_advance_ms: Annotated[
        CoercedInt,
        InForms(
            title="Show beats early (ms)",
            help="Makes up for the delay in LedFx and your lights. Raise it if beat "
            "effects light up late. 0 turns it off.",
            advanced=True,
        ),
    ] = Field(
        0,
        ge=0,
        le=200,
        description=(
            "Show beats this many milliseconds early, to make up for the time "
            "LedFx and your LEDs take to light them. 0: off, beats show when "
            "they are found. LedFx and a 16x16 WLED matrix were measured at "
            "about 26 ms on a test rig without a camera. The time your audio "
            "takes to reach LedFx was not measured, so tune it by eye: raise "
            "it while beat effects light late."
        ),
    )
    # Below half a second, the gaps between the beats of a drum would count as the end
    # of the music, and no beat would be found. v1 doesn't show it (V2_ONLY_SETTINGS).
    beat_hold_s: Annotated[
        CoercedFloat,
        InForms(
            title="Keep the beat during silence (seconds)",
            help="How long beat effects keep going after the sound stops. Raise it if "
            "they stop during a break in a song. Lower it if they go on for too long "
            "when the music is over.",
            advanced=True,
        ),
    ] = Field(2.0, ge=0.5, le=10.0, json_schema_extra={X_LEGACY: {"omit": True}})


# Frozen: LedFxConfig and the live audio/melbank objects share these instances,
# so a change must replace the model (replace_model), never write into it.
class AudioConfig(AudioInputConfig, AudioAnalysisConfig):
    """Persisted audio section: input and analysis settings together."""

    model_config = ConfigDict(extra="allow", frozen=True)


AUDIO_OF_A_NEW_CONFIG = AudioConfig(tempo_method=TEMPO_METHOD_OF_A_NEW_CONFIG)

# What LedFx does in silence: activate a scene, clear every virtual, or stop sending
# to the lights, so that a WLED or another program lights them.
SilenceAction = Literal["scene", "dark", "let_go"]


class SilenceSceneConfig(LedFxModel):
    """Settings for temporarily activating a scene while audio is silent."""

    enabled: Annotated[
        bool,
        InForms(
            title="Change the lights when the sound stops",
            help="When the sound comes back, the lights go back to what they were "
            "doing.",
            leads=True,
        ),
    ] = Field(False, description="Enable automatic silence scene handling")
    scene_id: SceneIdSetting | None = Field(
        None, description="Scene to activate after the configured silence timeout"
    )
    timeout_seconds: Annotated[
        CoercedFloat,
        InForms(
            title="Time of silence (seconds)",
            help="How long LedFx waits before it changes the lights.",
        ),
    ] = Field(
        5.0,
        ge=0.0,
        allow_inf_nan=False,
        description="Continuous silence duration before activating the scene",
    )
    # What to do with no scene: let go of the lights, or make them dark. v1 doesn't
    # show it (V2_ONLY_SETTINGS), and v2 shows it and scene_id as one action.
    let_go: bool = False

    @field_validator("let_go")
    @classmethod
    def _until_a_scene_is_chosen(cls, value: bool, info: ValidationInfo) -> bool:
        # v1 knows only scene_id: a scene chosen there ends it for good.
        return value and not info.data.get("scene_id")

    @property
    def action(self) -> SilenceAction:
        if self.scene_id:
            return "scene"
        return "let_go" if self.let_go else "dark"


# "gain": one shared gain for all bands; "pcen": aubio.pcen per band (melbank.py).
MelbankNormalization = Literal["gain", "pcen"]


class MelbankConfig(LedFxModel):
    model_config = ConfigDict(extra="allow", frozen=True)

    name: Annotated[
        str | None, InForms(help="What to call this range of the sound.")
    ] = Field(None, json_schema_extra={X_OMIT_DEFAULT: True})
    # Below the highest maximum, so that a bad max_frequency can always go back
    # to its default.
    min_frequency: Annotated[
        CoercedInt,
        InForms(title="Lowest frequency (Hz)", help="The lowest sound in this range."),
    ] = Field(20, ge=20, le=14999)
    max_frequency: Annotated[
        CoercedInt,
        InForms(
            title="Highest frequency (Hz)",
            help="The highest sound in this range. It has to be above the lowest.",
        ),
    ] = Field(15000, ge=20, le=15000)

    @field_validator("max_frequency")
    @classmethod
    def _above_min_frequency(cls, value: int, info: ValidationInfo) -> int:
        # No filterbank can be built without a range.
        lowest = info.data.get("min_frequency")
        if lowest is not None and value <= lowest:
            raise BadValue(
                Message(
                    "melbank_highest_frequency_too_low",
                    "max_frequency must be above min_frequency ({lowest})",
                    lowest=lowest,
                )
            )
        return value


# Three at least: audio.py reads the bass from the first melbank and the highs
# from the third.
MIN_MELBANKS = 3
# Each melbank of MelbanksConfig starts at 20 Hz.
MelbankEnd = Annotated[int, Field(ge=21, le=15000)]


class MelbanksConfig(LedFxModel):
    model_config = ConfigDict(extra="allow", frozen=True)

    samples: Annotated[
        CoercedInt,
        InForms(
            title="Bands",
            help="How many parts the sound is split into, from low to high.",
        ),
    ] = Field(24, ge=1, le=100)
    # 1 is infinite power (melbank.py), below 0 the response inverts.
    peak_isolation: Annotated[
        CoercedFloat,
        InForms(
            help="How far loud bands stand out from the ones beside them.",
            advanced=True,
            percent_of=1,
        ),
    ] = Field(0.4, ge=0.0, le=0.99)
    coeffs_type: Annotated[
        Literal["matt_mel", "triangle", "bark", "mel", "htk", "scott", "scott_mel"],
        InForms(
            title="Spacing of the bands",
            help="The formula that spreads the bands over the frequencies.",
            advanced=True,
        ),
    ] = "matt_mel"
    # A tuple, so the frozen, shared model can't be changed in place either.
    # Read only while there is no melbank_collection: LedFx builds the melbanks
    # from these and keeps them there (Melbanks.update_config). A change empties
    # a collection that LedFx built, not one written by hand (Settings.update).
    max_frequencies: Annotated[
        tuple[Annotated[MelbankEnd, coerce(int)], ...],
        InForms(
            title="Highest frequencies (Hz)",
            help="LedFx splits the sound once for each of these, so that an effect can follow only the bass, for example. It needs at least three.",
        ),
    ] = Field((350, 2000, 15000), min_length=MIN_MELBANKS)
    # Nothing reads it (Melbanks.update_config).
    min_frequency: Annotated[
        CoercedInt,
        InForms(
            title="Lowest frequency (Hz)",
            help="Changes nothing: the bands start at 20 Hz, or where "
            "melbank_collection says.",
            hidden=True,
        ),
    ] = Field(20, ge=0, le=15000)
    normalization: Annotated[
        MelbankNormalization,
        InForms(
            title="Quiet sounds",
            help="How bright quiet sounds get next to louder ones, such as highs "
            "beside loud bass.",
            labels={
                "gain": "Stay darker than loud ones",
                "pcen": "Get bright too (experimental)",
            },
            choice_help={
                "gain": "The loudest sound sets the level for all.",
                "pcen": "Each part of the sound has its own level.",
            },
        ),
    ] = Field(
        "gain",
        description=(
            "How each melbank's bands are scaled for effects. gain: one slowly "
            "adapting gain shared by all bands (the default). pcen "
            "(experimental): per-channel energy normalisation, where each band "
            "adapts to its own level, so quiet passages and high bands stay "
            "visible."
        ),
    )
    pcen_time_constant: Annotated[
        CoercedFloat,
        InForms(
            title="Time to get used to a level (seconds)",
            help="Only for quiet sounds that get bright too. Lower brings the lights "
            "back sooner after the music gets quieter. Higher keeps long notes bright "
            "for longer.",
            advanced=True,
        ),
    ] = Field(
        0.4,
        ge=0.05,
        le=10.0,
        allow_inf_nan=False,
        description=(
            "pcen only: seconds over which each band's level is averaged. "
            "Shorter recovers faster after the music gets quieter; longer "
            "keeps sustained notes brighter."
        ),
    )


class _WledSetting(LedFxModel):
    """Either key may be omitted, but not sent as null (voluptuous rejected it)."""

    @model_validator(mode="before")
    @classmethod
    def _reject_null(cls, data: object) -> object:
        if isinstance(data, dict) and None in data.values():
            raise BadValue(
                Message(
                    "wled_setting_empty",
                    "setting and user_enabled can be left out, but not set to null",
                )
            )
        return data


class WledStrSetting(_WledSetting):
    setting: str | None = Field(None, json_schema_extra={X_OMIT_DEFAULT: True})
    user_enabled: bool | None = Field(None, json_schema_extra={X_OMIT_DEFAULT: True})


class WledBoolSetting(_WledSetting):
    setting: bool | None = Field(None, json_schema_extra={X_OMIT_DEFAULT: True})
    user_enabled: bool | None = Field(None, json_schema_extra={X_OMIT_DEFAULT: True})


class WledIntSetting(_WledSetting):
    setting: int | None = Field(None, json_schema_extra={X_OMIT_DEFAULT: True})
    user_enabled: bool | None = Field(None, json_schema_extra={X_OMIT_DEFAULT: True})


class WledPreferences(LedFxModel):
    wled_preferred_mode: WledStrSetting = WledStrSetting(
        setting="UDP", user_enabled=False
    )
    realtime_gamma_enabled: WledBoolSetting = WledBoolSetting(
        setting=False, user_enabled=False
    )
    force_max_brightness: WledBoolSetting = WledBoolSetting(
        setting=False, user_enabled=False
    )
    realtime_dmx_mode: WledStrSetting = WledStrSetting(
        setting="MultiRGB", user_enabled=False
    )
    start_universe_setting: WledIntSetting = WledIntSetting(
        setting=1, user_enabled=False
    )
    dmx_address_start: WledIntSetting = WledIntSetting(setting=1, user_enabled=False)
    inactivity_timeout: WledIntSetting = WledIntSetting(setting=1, user_enabled=False)


# Frozen: Virtual.config and the virtual's config entry share one instance, so
# a change replaces the model (VirtualManager.set_config), never writes into it.
class VirtualConfig(LedFxModel):
    model_config = ConfigDict(frozen=True)

    name: Annotated[str, InForms(help="What you want to call it.")] = Field(
        description="Friendly name for the device"
    )
    mapping: Annotated[
        Literal["span", "copy"],
        InForms(
            title="Several devices or parts",
            help="Only for a light made of several parts: one effect goes across all "
            "of them, or each one shows the same thing.",
            labels={
                "span": "One effect across all of them",
                "copy": "The same on each",
            },
        ),
    ] = Field(
        "span",
        description="Span: Effect spans all segments. Copy: Effect copied on each segment",
        json_schema_extra={X_REQUIRED: True},
    )
    complex_segments: Annotated[bool, ADVANCED] = Field(
        False, description="Use complex segment mapping mode for performance"
    )
    grouping: Annotated[
        int,
        InForms(
            help="How many LEDs next to each other show the same color.", advanced=True
        ),
    ] = Field(
        1,
        ge=0,
        description="Number of physical pixels to combine into larger virtual pixel groups",
        json_schema_extra={X_REQUIRED: True},
    )
    icon_name: Annotated[
        str, InForms(title="Icon", help="The picture beside its name.")
    ] = Field("mdi:led-strip-variant", description="Icon for the device*")
    max_brightness: Annotated[
        CoercedFloat,
        InForms(
            title="Brightness of this light",
            help="At 50%, everything it shows is half as bright.",
            percent_of=1,
        ),
    ] = Field(1.0, ge=0, le=1, description="Max brightness for the device")
    center_offset: Annotated[
        int,
        InForms(
            title="Shift along the light",
            help="By how many LEDs, or groups of LEDs, the effect moves along the light. "
            "Below 0 it moves the other way.",
            advanced=True,
        ),
    ] = Field(0, description="Number of pixels from the perceived center of the device")
    preview_only: Annotated[
        bool,
        InForms(
            help="The light only shows on the page: LedFx sends nothing to its devices.",
            advanced=True,
        ),
    ] = Field(False, description="Preview the pixels without updating the devices")
    transition_time: Annotated[
        CoercedFloat,
        InForms(
            title="Transition time (seconds)",
            help="How long the change from one effect to the next takes, and the fade "
            "when the light is switched on or off.",
            advanced=True,
        ),
    ] = Field(0.4, ge=0, le=5, description="Length of transition between effects")
    transition_mode: Annotated[
        str,
        OneOf(_transition_modes),
        InForms(
            title="Transition",
            help="How one effect changes into the next.",
            choice_help={
                "Dissolve": "LED by LED, in random order.",
                "Push": "The old one moves out as the new one moves in.",
                "Slide": "The new one covers the old one from one end.",
                "Iris": "Opens from the middle.",
                "None": "The new one appears at once.",
            },
            advanced=True,
        ),
    ] = Field("Add", description="Type of transition between effects")
    frequency_min: Annotated[
        CoercedInt,
        InForms(
            title="Lowest frequency (Hz)",
            help="The lowest sound that the light reacts to.",
            advanced=True,
        ),
    ] = Field(
        20,
        ge=20,
        le=15000,
        description="Lowest frequency for this virtual's audio reactive effects",
    )
    frequency_max: Annotated[
        CoercedInt,
        InForms(
            title="Highest frequency (Hz)",
            help="The highest sound that the light reacts to.",
            advanced=True,
        ),
    ] = Field(
        15000,
        ge=20,
        le=15000,
        description="Highest frequency for this virtual's audio reactive effects",
    )
    rows: Annotated[
        int, InForms(help="How many rows of LEDs the light has: 1 for a strip.")
    ] = Field(1, ge=1, description="Amount of rows. > 1 if this virtual is a matrix")
    rotate: Annotated[
        CoercedInt,
        InForms(
            title="Rotate",
            help="How many quarter turns the picture is rotated.",
        ),
    ] = Field(0, ge=0, le=3, description="90 Degree rotations")


# Optional-without-default: absent from config.json when None (never "null").
_UNSET: JsonDict = {X_OMIT_DEFAULT: True}


def _legacy_type(legacy_type: str, default: JsonValue) -> JsonDict:
    """Collections were untyped list/dict in the pre-overhaul core schema."""
    return {X_LEGACY: {"type": legacy_type, "default": default}}


def _empty_to_none(value: object) -> object:
    return None if value == {} else value


class EffectPart(LedFxModel):
    """An effect that another one runs itself (ledfx.effects.parts)."""

    type: str
    config: dict[str, object] = {}


# By the name that the effect has for each. Not written when there are none.
EffectParts = Annotated[dict[str, EffectPart], Field(exclude_if=operator.not_)]


class EffectEntry(EffectPart):
    parts: EffectParts = {}


def copied_parts(parts: Mapping[str, EffectPart]) -> dict[str, EffectPart]:
    """For something else that stores them: each is changed on its own."""
    return {name: part.model_copy(deep=True) for name, part in parts.items()}


class HasParts(Protocol):
    """What stores an effect."""

    @property
    def parts(self) -> Mapping[str, EffectPart]: ...


Stored = TypeVar("Stored", bound=HasParts)


def effects_in(
    effect_type: str, stored: Stored
) -> Iterator[tuple[str, Stored | EffectPart]]:
    """An effect that is stored, and the parts of it: the type of each, and what
    holds its settings. Whoever looks through stored effects goes by this, so that
    no part is left out."""
    yield effect_type, stored
    for part in stored.parts.values():
        yield part.type, part


class HoldsSecrets(LedFxModel):
    """Its values can hold a password or token. The text of a validation error
    can go to the log, so it doesn't quote them; errors() still has them."""

    model_config = ConfigDict(hide_input_in_errors=True)


HubType = Literal["hue", "openrgb"]
# The settings in a device's config that are its hub's, by the type of both.
HUB_SETTINGS: Mapping[str, frozenset[str]] = {
    "hue": frozenset({"ip_address", "username", "clientkey"}),
    "openrgb": frozenset({"ip_address", "port"}),
}


class HubLogin(HoldsSecrets):
    """What a Hue bridge gave LedFx when its button was pressed."""

    username: Annotated[str | None, Secret()] = Field(
        None, json_schema_extra={X_OMIT_DEFAULT: True}
    )
    clientkey: Annotated[str | None, Secret()] = Field(
        None, json_schema_extra={X_OMIT_DEFAULT: True}
    )


class HubEntry(HoldsSecrets):
    """A bridge or a server with devices behind it (ledfx.configuration.hubs)."""

    id: str = Field(frozen=True)
    type: HubType = Field(frozen=True)
    name: str
    # A host as the devices' ip_address has it, which their config checks. With
    # another address, port or login it is another entry (HubManager).
    address: str = Field(frozen=True)
    port: int = Field(ge=1, le=65535, frozen=True)
    # Not in the entry's text, which goes to the log.
    login: HubLogin | None = Field(None, repr=False, frozen=True)
    # Of the Hue bridge that has made or accepted the login: its id, and the SHA-256
    # of its certificate. Only the bridge with both gets requests from now on.
    bridge_id: str | None = Field(None, json_schema_extra={X_OMIT_DEFAULT: True})
    certificate: str | None = Field(
        None, pattern="^[0-9a-f]{64}$", json_schema_extra={X_OMIT_DEFAULT: True}
    )

    @model_validator(mode="before")
    @classmethod
    def _without_found_at(cls, data: object) -> object:
        """Development versions of 3.0.0 stored where LedFx had found a bridge."""
        if isinstance(data, dict):
            return {name: value for name, value in data.items() if name != "found_at"}
        return data


class DeviceEntry(HoldsSecrets):
    id: DeviceId
    type: str
    # The hub that has the device's address and login. None: they are in config.
    hub_id: str | None = Field(None, json_schema_extra={X_OMIT_DEFAULT: True})
    # Not in the entry's text, which goes to the log.
    config: dict[str, object] = Field(repr=False)
    # What tells it from others of its type, also at another address: a WLED's
    # MAC address, as its Finder reads it (Seen.id). None for a type that doesn't
    # tell, or that LedFx hasn't reached yet. v1 doesn't show it (ConfigEndpoint).
    hardware_id: str | None = Field(None, json_schema_extra=_UNSET)

    @field_validator("config")
    @classmethod
    def _without_what_its_hub_has(
        cls, config: dict[str, object], info: ValidationInfo
    ) -> dict[str, object]:
        """A device behind a hub has no address or login of its own: a file could
        name another address there, for the login that the hub has."""
        if info.data.get("hub_id") is None:
            return config
        from_hub = HUB_SETTINGS.get(info.data.get("type", ""), frozenset())
        dropped = sorted(config.keys() & from_hub)
        if not dropped:
            return config
        _LOGGER.warning(
            "Device %r: its bridge or server has its %s, so what the device's own"
            " config says is dropped",
            info.data.get("id"),
            ", ".join(dropped),
        )
        return {name: config[name] for name in config if name not in from_hub}


class IgnoredFind(LedFxModel):
    """A device or hub on the network that nobody wants to be offered."""

    type: str
    name: str


class DevicePart(LedFxModel):
    """Which device a part virtual belongs to (a WLED segment, a LIFX
    Mirror ring, a Launchpad pad group), and which of its parts it is."""

    device_id: DeviceIdSetting
    # The device's own key for the part: "segment-0", "front", "topbar".
    # None when LedFx can't tell which part it is (a link given to a
    # virtual an older config stored).
    part: str | None


def segment_format_problem(segment: object) -> str | None:
    """What to say when segment is not [device_id, start, end, invert], as
    config.json and v1 hold one; None when it is."""
    if (
        isinstance(segment, (list, tuple))
        and len(segment) == 4
        and isinstance(segment[0], str)
        and isinstance(segment[1], int)
        and isinstance(segment[2], int)
    ):
        return None
    return (
        f"Invalid segment format: {segment}, should be [device_id, start, end, invert]"
    )


def _well_formed_segment(segment: object) -> object:
    problem = segment_format_problem(segment)
    if problem is not None:
        raise PydanticCustomError(MALFORMED_ENTRY, "{problem}", {"problem": problem})
    return segment


class VirtualEntry(LedFxModel):
    id: VirtualId
    config: VirtualConfig
    segments: list[Annotated[list[object], BeforeValidator(_well_formed_segment)]] = []
    is_device: DeviceIdSetting | Literal[False] = False
    auto_generated: bool = False
    # Set on a device part's virtual (VirtualManager.add_sub_virtuals).
    part_of: DevicePart | None = Field(None, json_schema_extra=_UNSET)
    # None (never toggled) is not written, so a save never pauses virtuals.
    active: bool | None = Field(None, json_schema_extra=_UNSET)
    effect: Annotated[EffectEntry | None, BeforeValidator(_empty_to_none)] = Field(
        None, json_schema_extra=_UNSET
    )
    effects: dict[str, EffectEntry] = {}
    last_effect: str | None = Field(None, json_schema_extra=_UNSET)
    # DMX Input device-level mute; None (never toggled) is not written.
    dmx_paused: bool | None = Field(None, json_schema_extra=_UNSET)


# ---- manager arguments (plain data; ledfx.virtuals.VirtualManager takes them) ----


class Segment(NamedTuple):
    """One run of a device's pixels in a virtual (end inclusive)."""

    device_id: str
    start: int
    end: int
    invert: bool


class SetEffectAllResult(NamedTuple):
    """How VirtualManager.set_effect_all went, per virtual."""

    applied: int
    blocked: int
    failed: int


class ApplyConfigResult(NamedTuple):
    """How VirtualManager.apply_global_config went, per running effect: updated,
    skipped (it has none of the settings) or failed (it refused them)."""

    updated: int
    skipped: int
    failed: int


ROTATE_WITHOUT_ROWS = Message("rotate_without_rows", "rotate needs more than one row")
LOWEST_FREQUENCY_TOO_HIGH = Message(
    "lowest_frequency_too_high", "The lowest frequency must be below the highest"
)
_NOT_A_FRACTION = Sentence(
    "setting_not_a_fraction", "{setting} must be between 0 and 1"
)


@dataclass(frozen=True)
class GlobalEffectUpdate:
    """Settings VirtualManager.apply_global_config writes into running effects
    (None: leave as is). The fractions are 0..1 and background_color a color
    string or the id of a palette entry (Invalid at body.<field> otherwise); a
    gradient is resolved when it is applied."""

    gradient: str | None = None
    background_color: str | None = None
    background_brightness: float | None = None
    brightness: float | None = None
    flip: bool | None = None
    mirror: bool | None = None

    def __post_init__(self) -> None:
        for field in ("background_brightness", "brightness"):
            value = getattr(self, field)
            if value is not None and not 0.0 <= value <= 1.0:
                raise Invalid(_NOT_A_FRACTION(setting=field), loc=("body", field))
        color = self.background_color
        if color is not None and not is_id(IdKind.COLOR, color):
            try:
                validate_color(color)
            except ValueError as err:
                raise Invalid(told_in(err), loc=("body", "background_color")) from err


@dataclass(frozen=True)
class OneshotParams:
    """A flash: a color, an envelope in milliseconds and a brightness
    (0..1; Invalid otherwise)."""

    color: str = "white"
    ramp_ms: float = 0
    hold_ms: float = 0
    fade_ms: float = 0
    brightness: float = 1.0

    def __post_init__(self) -> None:
        if not 0.0 <= self.brightness <= 1.0:
            raise Invalid(
                _NOT_A_FRACTION(setting="brightness"), loc=("body", "brightness")
            )


@dataclass(frozen=True)
class Highlight:
    """A device's pixel range (inclusive) to light on a calibrating virtual."""

    device_id: str
    start: int
    end: int
    flip: bool = False


@dataclass(frozen=True)
class PatternPart:
    """A device's pixel range (inclusive) that a test pattern shows in one
    color."""

    start: int
    end: int
    color: str


class IntegrationEntry(HoldsSecrets):
    id: str
    type: str
    active: bool = False
    # qlc/mqtt/mqtt_hass keep a list here; other integrations a dict.
    data: list[object] | dict[str, object] = {}
    # Not in the entry's text, which goes to the log.
    config: Annotated[dict[str, object], Field(repr=False)] = {}


class SceneVirtual(LedFxModel):
    type: str | None = Field(None, json_schema_extra=_UNSET)
    # None (absent) differs from {}: a legacy entry without config is skipped.
    config: dict[str, object] | None = Field(None, json_schema_extra=_UNSET)
    parts: EffectParts = {}
    action: str | None = Field(None, json_schema_extra=_UNSET)
    preset: str | None = Field(None, json_schema_extra=_UNSET)


class Scene(LedFxModel):
    name: str
    scene_image: str = "Wallpaper"
    scene_tags: str | None = Field(None, json_schema_extra=_UNSET)
    scene_puturl: str | None = Field(None, json_schema_extra=_UNSET)
    scene_payload: str | None = Field(None, json_schema_extra=_UNSET)
    scene_midiactivate: str | None = Field(None, json_schema_extra=_UNSET)
    virtuals: dict[VirtualIdSetting, SceneVirtual] = {}


class PlaylistItem(LedFxModel):
    scene_id: SceneIdSetting
    duration_ms: int | None = Field(None, ge=500, json_schema_extra=_UNSET)


JITTER_MIN_ABOVE_MAX = Message(
    "playlist_jitter_min_above_max", "factor_min must not be more than factor_max"
)


class Jitter(LedFxModel):
    model_config = ConfigDict(extra="allow")

    enabled: bool = False
    # inf would overflow the int() of the sampled duration.
    factor_min: CoercedFloat = Field(1.0, ge=0.0, allow_inf_nan=False)
    factor_max: CoercedFloat = Field(1.0, ge=0.0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _bounds(self) -> "Jitter":
        if self.factor_max < self.factor_min:
            raise BadValue(
                JITTER_MIN_ABOVE_MAX,
                v1_text="jitter.factor_max must be >= factor_min",
            )
        return self


class PlaylistTiming(LedFxModel):
    model_config = ConfigDict(extra="allow")

    jitter: Jitter = Jitter()


PlaylistMode = Literal["sequence", "shuffle"]


class Playlist(LedFxModel):
    model_config = ConfigDict(extra="allow")

    id: PlaylistId
    name: str
    items: list[PlaylistItem]
    default_duration_ms: int = Field(500, ge=500)
    mode: PlaylistMode = "sequence"
    timing: PlaylistTiming = PlaylistTiming()
    tags: list[object] = []
    image: str | None = "Wallpaper"


class Preset(LedFxModel):
    name: str
    config: dict[str, object] = {}
    parts: EffectParts = {}


class MelbankCollectionEntry(LedFxModel):
    id: str
    config: MelbankConfig


class _NetworkAudioServerConfig(LedFxModel):
    # What people call it. None until somebody names it: one from before the names, or
    # from v1. v1's schemas don't have it (V2_ONLY_SETTINGS).
    server_name: str | None = Field(None, json_schema_extra={X_OMIT_DEFAULT: True})


class SendspinServerConfig(_NetworkAudioServerConfig):
    # Literals (not imported): ledfx.sendspin pulls optional deps. Pinned by a test.
    server_url: str = "ws://192.168.1.12:8927/sendspin"
    client_name: str = "LedFx"


class SnapcastServerConfig(_NetworkAudioServerConfig):
    # Checked here too: a config.json edited by hand skips the API's checks.
    host: Annotated[str, AfterValidator(checked_host)]
    port: int = Field(DEFAULT_PORT, ge=1, le=65535)
    client_name: Annotated[str, AfterValidator(checked_client_name)] = (
        DEFAULT_CLIENT_NAME
    )


class NowPlayingGradient(LedFxModel):
    enabled: bool = False
    variant: Literal["led_safe", "led_punchy", "led_max"] = "led_punchy"
    virtual_ids: list[VirtualIdSetting] = []


class NowPlayingTrackText(LedFxModel):
    # Off by default, like every section: enabling Now Playing
    # should not immediately start pushing to virtuals.
    enabled: bool = False
    duration: CoercedInt = Field(60, ge=0, le=60)
    virtual_ids: list[VirtualIdSetting] = []
    preset: str = ""


class NowPlayingAlbumArt(LedFxModel):
    enabled: bool = False
    duration: CoercedInt = Field(10, ge=0, le=60)
    virtual_ids: list[VirtualIdSetting] = []


class NowPlayingConfig(LedFxModel):
    gradient: NowPlayingGradient = NowPlayingGradient()
    track_text: NowPlayingTrackText = NowPlayingTrackText()
    album_art: NowPlayingAlbumArt = NowPlayingAlbumArt()


class SavedColor(LedFxModel):
    """A color the user saved, by its id in LedFxConfig.user_colors."""

    name: str
    value: ColorValue


class SavedGradient(LedFxModel):
    """A gradient the user saved, by its id in LedFxConfig.user_gradients."""

    name: str
    value: GradientValue


class EffectDefinition(LedFxModel):
    """An effect the user built, by its id in LedFxConfig.effect_definitions.
    The definition is checked when it is used, so that one from a newer LedFx is
    kept."""

    name: str
    definition: dict[str, object]


# A pad is drawn as it is, so one that does not parse, or a gradient with no
# color stops, is refused here rather than when it is drawn.
PadColor = Annotated[str, AfterValidator(validate_gradient)]


class VenuePad(LedFxModel):
    """A color-override pad: a solid color or a gradient string."""

    color: PadColor | None = Field(None, json_schema_extra=_UNSET)
    gradient: PadColor | None = Field(None, json_schema_extra=_UNSET)


# The frontend's pad-grid editor caps each axis at 16. The bound also stops a
# huge grid from allocating rows*cols pads (see VenueManager.create/update).
VENUE_GRID_MAX = 16


class VenueColorPads(LedFxModel):
    rows: int = Field(4, ge=1, le=VENUE_GRID_MAX)
    cols: int = Field(4, ge=1, le=VENUE_GRID_MAX)
    pads: list[VenuePad] = []  # row-major


class Venue(LedFxModel):
    name: str
    virtual_ids: list[VirtualIdSetting] = []
    paused: bool = False  # mutes DMX Input takeover for this venue
    color_pads: VenueColorPads = VenueColorPads()


class SongMoment(LedFxModel):
    """A moment of a song, at which LedFx starts a scene."""

    id: str
    scene_id: SceneId
    title: str
    # None is known of an old one whose name had no artist in it.
    artist: str = ""
    # Spotify's id of the song.
    song_id: str | None = None
    duration_ms: int | None = Field(None, ge=0)
    position_ms: int | float = Field(allow_inf_nan=False)


class ImageCacheConfig(LedFxModel):
    model_config = ConfigDict(extra="allow")

    max_size_mb: int = 500
    max_items: int = 500


class MigrationReportFile(LedFxModel):
    """The report of the migration that this config went through
    (ledfx.configuration.migration_report)."""

    file: str
    from_version: int
    to_version: int
    created: str
    # The user has seen it. The file stays: each browser needs it once.
    acknowledged: bool = False


class LedFxConfig(HoldsSecrets):
    """The persisted config.json (minus schema_version/configuration_version)."""

    host: Annotated[
        str,
        InForms(
            title="Listen on",
            help="An address of the computer LedFx runs on. 0.0.0.0 is all of them, and 127.0.0.1 is for that computer only.",
            advanced=True,
        ),
    ] = Field("0.0.0.0", json_schema_extra={X_RESTART: True})
    port: Annotated[
        int, InForms(help="Where LedFx and its web page can be reached.", advanced=True)
    ] = Field(8888, json_schema_extra={X_RESTART: True})
    port_s: Annotated[
        int,
        InForms(
            title="HTTPS port",
            help="LedFx can also be reached here over HTTPS, if it has a certificate.",
            advanced=True,
        ),
    ] = Field(8443, title="HTTPS Port", json_schema_extra={X_RESTART: True})
    dev_mode: Annotated[
        bool,
        InForms(
            title="Developer mode",
            help="For work on LedFx itself: mistakes in its code that LedFx would "
            "otherwise only log become errors.",
            advanced=True,
        ),
    ] = Field(False, json_schema_extra={X_RESTART: True})
    hubs: list[HubEntry] = Field(
        list[HubEntry](), json_schema_extra={X_LEGACY: {"omit": True}}
    )
    devices: list[DeviceEntry] = Field(
        list[DeviceEntry](), json_schema_extra=_legacy_type("array", [])
    )
    virtuals: list[VirtualEntry] = Field(
        list[VirtualEntry](), json_schema_extra=_legacy_type("array", [])
    )
    audio: Annotated[
        AudioConfig,
        InForms(
            help="Where the music comes from, and how LedFx finds beats and notes in it.",
            default=AUDIO_OF_A_NEW_CONFIG.model_dump(mode="json"),
        ),
    ] = Field(AudioConfig(), json_schema_extra=_legacy_type("dict", {}))
    silence_scene: Annotated[
        SilenceSceneConfig,
        InForms(help="What the lights do while no music is playing."),
    ] = Field(
        SilenceSceneConfig(),
        json_schema_extra={
            **_legacy_type("dict", {}),
            X_LEGACY: {"omit": True},
        },
    )
    melbank_collection: Annotated[
        list[MelbankCollectionEntry],
        InForms(
            help="The ranges of the sound that LedFx listens to, each from its lowest "
            "to its highest frequency. They can overlap."
        ),
    ] = Field(
        list[MelbankCollectionEntry](),
        json_schema_extra={X_RESTART: True, **_legacy_type("array", [])},
    )

    @field_validator("melbank_collection")
    @classmethod
    def _none_or_enough_melbanks(
        cls, value: list[MelbankCollectionEntry]
    ) -> list[MelbankCollectionEntry]:
        if 0 < len(value) < MIN_MELBANKS:
            raise BadValue(
                Message(
                    "melbanks_too_few",
                    "melbank_collection needs at least {least} melbanks (for the bass, "
                    "the mids and the highs), or none, so that they are built from "
                    "melbanks.max_frequencies",
                    least=MIN_MELBANKS,
                )
            )
        return value

    melbanks: Annotated[
        MelbanksConfig,
        InForms(help="How LedFx splits the sound into bands for the effects."),
    ] = Field(MelbanksConfig(), json_schema_extra=_legacy_type("dict", {}))
    user_presets: dict[str, dict[str, Preset]] = Field(
        dict[str, dict[str, Preset]](),
        json_schema_extra=_legacy_type("dict", {}),
    )
    scenes: dict[str, Scene] = Field(
        dict[str, Scene](), json_schema_extra=_legacy_type("dict", {})
    )
    playlists: dict[str, Playlist] = Field(
        dict[str, Playlist](), json_schema_extra=_legacy_type("dict", {})
    )
    integrations: list[IntegrationEntry] = Field(
        list[IntegrationEntry](), json_schema_extra=_legacy_type("array", [])
    )
    # No restart: PreviewSampler._encode (ledfx/preview.py) reads it for every
    # visualisation frame.
    transmission_mode: Literal["compressed", "uncompressed"] = "compressed"
    visualisation_fps: int = Field(30, ge=1, le=60)
    visualisation_maxlen: int = Field(81, ge=5, le=65536)
    preview_max_fps: Annotated[
        int,
        InForms(
            title="Most preview frames per second",
            help="The limit for previews in API v2, even if a page asks for more. A lower value saves work on a small computer; the lights keep their own frame rate.",
            advanced=True,
        ),
    ] = Field(
        120,
        ge=1,
        le=120,
        description="The most frames a second that a preview of a light gets in"
        " API v2, also when a page asks for more. A lower value saves work on a"
        " small computer; the lights keep their own frame rate",
        json_schema_extra={X_LEGACY: {"omit": True}},
    )
    global_transitions: Annotated[
        bool,
        InForms(
            title="One transition for all lights",
            help="Changing one light's transition changes it for every other light too.",
            advanced=True,
        ),
    ] = Field(
        True,
        description="Changes to any virtual's transitions apply to all other virtuals",
        json_schema_extra={X_RESTART: True},
    )
    user_colors: dict[str, SavedColor] = Field(
        dict[str, SavedColor](), json_schema_extra=_legacy_type("dict", {})
    )
    user_gradients: dict[str, SavedGradient] = Field(
        dict[str, SavedGradient](), json_schema_extra=_legacy_type("dict", {})
    )
    effect_definitions: dict[str, EffectDefinition] = Field(
        dict[str, EffectDefinition](), json_schema_extra={X_LEGACY: {"omit": True}}
    )
    # What buttons and faders do, as ledfx.controls has it. Not checked here: one that
    # a later LedFx stored stays as it is.
    control_mappings: list[dict[str, object]] = Field(
        list[dict[str, object]](), json_schema_extra={X_LEGACY: {"omit": True}}
    )
    # Nothing reads it since 3.0.0. It is kept for v1, and for people who go back to 2.2.1.
    scan_on_startup: bool = False
    find_devices: Annotated[
        bool,
        InForms(
            title="Look for devices",
            help="LedFx listens for devices on your network, and searches now and "
            "then. It doesn't add any automatically.",
        ),
    ] = Field(
        True,
        description="Listen for devices on the network, and search for them every"
        " ten minutes. GET /found-devices lists what LedFx found. It adds none by itself",
        json_schema_extra={X_LEGACY: {"omit": True}},
    )
    # What GET /found-devices shows as ignored, by its key there.
    ignored_found: dict[str, IgnoredFind] = Field(
        dict[str, IgnoredFind](), json_schema_extra={X_LEGACY: {"omit": True}}
    )
    create_segments: Annotated[
        bool,
        InForms(
            title="A light for each WLED segment",
            help="When you add a WLED, LedFx also makes one for each segment, whatever "
            "the WLED's own setting says.",
            advanced=True,
        ),
    ] = False
    openrgb_create_segments: Annotated[
        bool,
        InForms(
            title="A light for each OpenRGB zone",
            help="When you add a device from OpenRGB, LedFx also makes one for each "
            "zone, whatever the device's own setting says.",
            advanced=True,
        ),
    ] = False
    flush_on_deactivate: Annotated[
        bool,
        InForms(
            title="Dark when a light stops",
            help="When a light stops, its LEDs go black, even on a device that other "
            "lights still use. A light that's switched off fades out first. Pausing "
            "sending also turns all lights black.",
            default=True,
            advanced=True,
        ),
    ] = False
    wled_preferences: WledPreferences = Field(
        WledPreferences(), json_schema_extra=_legacy_type("dict", {})
    )
    global_brightness: Annotated[
        CoercedFloat,
        InForms(
            title="Brightness of all lights",
            help="At 50%, every light is half as bright as its own settings make it.",
            percent_of=1,
        ),
    ] = Field(1.0, ge=0, le=1.0)
    ui_brightness_boost: CoercedFloat = Field(0.0, ge=0, le=1.0)
    startup_scene_id: Annotated[
        SceneIdSetting,
        InForms(
            title="Scene at startup",
            help="Without one, the lights carry on with what they showed when LedFx "
            "stopped.",
        ),
    ] = SceneId("")
    startup_playlist_id: Annotated[
        PlaylistIdSetting,
        InForms(
            title="Playlist at startup",
            help="It starts right after the scene at startup, and can change the "
            "same lights.",
        ),
    ] = PlaylistId("")
    lifx_broadcast_address: Annotated[
        IPv4,
        InForms(
            title="LIFX broadcast address",
            help="Where LedFx looks for LIFX lights. 255.255.255.255 is the network "
            "that LedFx is on.",
            advanced=True,
        ),
    ] = "255.255.255.255"
    lifx_discovery_timeout: int = Field(30, ge=1, le=120)
    instance_id: str = Field("", json_schema_extra=_RO)
    sendspin_servers: dict[str, SendspinServerConfig] = Field(
        dict[str, SendspinServerConfig](),
        json_schema_extra=_legacy_type("dict", {}),
    )
    sendspin_always_on: Annotated[
        bool,
        InForms(
            title="Stay connected to Sendspin",
            help="LedFx stays connected to the chosen server as a player, even while "
            "no light needs sound. Off: it connects when one does.",
            advanced=True,
        ),
    ] = True
    snapcast_servers: dict[str, SnapcastServerConfig] = Field(
        dict[str, SnapcastServerConfig](),
        json_schema_extra=_legacy_type("dict", {}),
    )
    snapcast_always_on: Annotated[
        bool,
        InForms(
            title="Stay connected to Snapcast",
            help="LedFx stays connected to the chosen server as a client, even while "
            "no light needs sound. Off: it connects when one does.",
            advanced=True,
        ),
    ] = True
    # Opt-in, and deliberately default False. Enabling it lets LedFx read
    # the OS media session: the track title can end up rendered on a
    # matrix, the artist and title are sent to MusicBrainz to look up
    # cover art, and that art is cached to disk. None of that should
    # happen to somebody who never asked for it. A Sendspin server is one
    # the user added, so it is not behind this switch.
    now_playing_enabled: bool = Field(
        False,
        description="Show what the media players on this computer play (Windows and Linux). Artist and title go to MusicBrainz to find a cover. A Sendspin server sets the track and its cover also when this is off",
    )
    now_playing: NowPlayingConfig = Field(
        NowPlayingConfig(), json_schema_extra=_legacy_type("dict", {})
    )
    # None is no: only a user who chose it sends anything (LedFxCore.
    # reconcile_crash_reports). An import keeps LedFx's own answer.
    crash_reports: Annotated[
        bool | None,
        InForms(
            title="Crash reports",
            help="Sends a report to LedFx's developers, at sentry.io, when something "
            "goes wrong in LedFx. A report contains the versions of LedFx and Python, "
            "the type of system, the type of error, where in the code and in which "
            "thread it happened, and the steps in the code that led up to it. Messages "
            "are left out because they can contain names of devices, addresses, files "
            "and settings. LedFx sends nothing until you choose.",
        ),
    ] = Field(
        None,
        description="Send a report to LedFx's developers, at sentry.io, when"
        " something goes wrong in LedFx. A report holds the version of LedFx and"
        " Python, the kind of system, the kind of error, where in the code and in"
        " which thread it happened, and which steps in the code came before it."
        " Messages are left"
        " out, as they can hold names of devices, addresses, files and settings."
        " Until you choose, LedFx sends nothing",
        json_schema_extra={X_LEGACY: {"omit": True}},
    )
    # None is no: LedFx looks by itself only when a user chose it (Updates). An
    # import keeps LedFx's own answer.
    check_for_updates: Annotated[
        bool | None,
        InForms(
            title="Check for updates",
            help="LedFx checks for a new version automatically when it starts and "
            "about once a day, by asking GitHub for its latest release. It won't do "
            "this until you choose. When you check yourself, LedFx always asks.",
        ),
    ] = Field(
        None,
        description="Ask GitHub for the newest release of LedFx when it starts and"
        " about once a day while it runs. Until you choose, LedFx doesn't. When"
        " somebody looks for updates, LedFx asks whatever this says",
        json_schema_extra={X_LEGACY: {"omit": True}},
    )
    venues: dict[str, Venue] = Field(
        dict[str, Venue](), json_schema_extra=_legacy_type("dict", {})
    )
    allowed_origins: Annotated[
        list[str],
        InForms(
            title="Web pages that may use LedFx",
            help="Their addresses, such as https://ledfx.example.com. LedFx's own page "
            "is always allowed, and so are pages on your network. * lets every website "
            "change your LedFx.",
            advanced=True,
        ),
    ] = Field(
        list[str](),
        description='Extra web origins (e.g. "https://ledfx.example.com") allowed to use the API from a browser. "*" allows every origin',
    )
    allowed_hosts: Annotated[
        list[str],
        InForms(
            title="Names that LedFx is reached by",
            help="For example ledfx.example.com, if you've given LedFx a name of your "
            "own. Local names and IP addresses always work. * allows every name.",
            advanced=True,
        ),
    ] = Field(
        list[str](),
        description='Extra host names (e.g. "ledfx.example.com") that browsers may use to reach LedFx. "*" allows every name',
    )
    allow_null_origin: Annotated[
        bool,
        InForms(
            title="Web pages without an address",
            help="Lets a page that you opened from a file use LedFx. Leave it off "
            "unless you need it: any website can make such a page.",
            advanced=True,
        ),
    ] = Field(False, description='Accept browser requests whose Origin is "null"')
    song_moments: list[SongMoment] = Field(
        list[SongMoment](), json_schema_extra={X_LEGACY: {"omit": True}}
    )
    # Keys older builds only tolerated via ALLOW_EXTRA; not in the legacy schema.
    debug_asyncio: bool = Field(
        False, json_schema_extra={**_RO, X_LEGACY: {"omit": True}}
    )
    image_cache: ImageCacheConfig = Field(
        ImageCacheConfig(), json_schema_extra={X_LEGACY: {"omit": True}}
    )
    migration_report: MigrationReportFile | None = Field(
        None, json_schema_extra={X_LEGACY: {"omit": True}}
    )


def _marked(key: str) -> frozenset[str]:
    return frozenset(
        name
        for name, info in LedFxConfig.model_fields.items()
        if isinstance(info.json_schema_extra, dict) and info.json_schema_extra.get(key)
    )


RESTART_FIELDS = _marked(X_RESTART)
