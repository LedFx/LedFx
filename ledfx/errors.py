"""Domain errors raised by managers; v1 and v2 map them to HTTP responses."""

from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, ClassVar

from pydantic_core import PydanticCustomError
from typing_extensions import override

from ledfx.messages import BadValue, Message, MessageValue, Sentence, Told, message_in

if TYPE_CHECKING:
    from pydantic import ValidationError
    from pydantic_core import ErrorDetails

    from ledfx.core import LedFxCore


# People call a virtual a light, a venue a set of pads, an asset a picture, and a hub what
# it is. v2 says so to them; v1 and the log don't.
_FOR_PEOPLE = {
    "virtual": "light",
    "Virtual": "Light",
    "pad_set": "set of pads",
    "Venue": "Set of pads",
    "Asset": "Picture",
    "Built-in asset": "Built-in picture",
    "hub": "bridge or server",
    "Hub": "Bridge or server",
}


def for_people(kind: str) -> str:
    """What people call a thing of this kind."""
    return _FOR_PEOPLE.get(kind, kind)


class LedFxError(Exception):
    """Base domain error: an HTTP status, a Problem type suffix and a title.

    detail is for people, and what v2 answers: it calls a thing by its name.
    str() is what v1 answers and the log shows. with_ids is that text, where
    it is another one than detail: it calls things by their ids, and a light a
    virtual.

    message is detail with its key and values, for clients in other languages.
    None for a sentence that has no key yet."""

    status: ClassVar[int] = 500
    problem: ClassVar[str] = "internal"
    title: ClassVar[str] = "Internal error"

    def __init__(
        self,
        detail: Told,
        *,
        loc: tuple[str | int, ...] = (),
        with_ids: str | None = None,
    ) -> None:
        super().__init__(str(detail) if with_ids is None else with_ids)
        self.detail = str(detail)
        self.message: Message | None = message_in(detail)
        self.loc = loc

    @property
    def told(self) -> Told:
        """What to tell people: with its key, if it has one."""
        return self.message or self.detail


# By the kind that NotFound is raised with.
_NOT_FOUND = {
    "A copy of": Sentence("picture_copy_not_found", "LedFx has no copy of '{id}'"),
    "Asset": Sentence("picture_not_found", "Picture '{id}' not found"),
    "Built-in asset": Sentence(
        "builtin_picture_not_found", "Built-in picture '{id}' not found"
    ),
    "Control mapping": Sentence(
        "control_mapping_not_found", "Control mapping '{id}' not found"
    ),
    "Device": Sentence("device_not_found", "Device '{id}' not found"),
    "Draft": Sentence(
        "tried_out_effect_not_found", "No effect '{id}' is being tried out"
    ),
    "Effect": Sentence("effect_not_found", "Effect '{id}' not found"),
    "Effect type": Sentence("effect_type_not_found", "Effect type '{id}' not found"),
    "Flash": Sentence("flash_not_found", "No flash '{id}' is running"),
    "Found device": Sentence("found_device_not_found", "Found device '{id}' not found"),
    "Hub": Sentence("hub_not_found", "Bridge or server '{id}' not found"),
    "Integration": Sentence("integration_not_found", "Integration '{id}' not found"),
    "Integration type": Sentence(
        "integration_type_not_found", "Integration type '{id}' not found"
    ),
    "Job": Sentence("job_not_found", "Job '{id}' not found"),
    "Language": Sentence(
        "language_not_found", "LedFx has no texts in the language '{id}'"
    ),
    "License": Sentence("license_not_found", "LedFx has no license '{id}'"),
    "Listener": Sentence("qlc_listener_not_found", "Listener '{id}' not found"),
    "Mapping": Sentence("dmx_mapping_not_found", "Mapping '{id}' not found"),
    "Part": Sentence("effect_part_not_found", "The effect has no part '{id}'"),
    "Playlist": Sentence("playlist_not_found", "Playlist '{id}' not found"),
    "Preset": Sentence("preset_not_found", "Preset '{id}' not found"),
    "Scene": Sentence("scene_not_found", "Scene '{id}' not found"),
    "Schema": Sentence("schema_not_found", "Schema '{id}' not found"),
    "Sendspin server": Sentence(
        "sendspin_server_not_found", "Sendspin server '{id}' not found"
    ),
    "Snapcast server": Sentence(
        "snapcast_server_not_found", "Snapcast server '{id}' not found"
    ),
    "Song moment": Sentence("song_moment_not_found", "Song moment '{id}' not found"),
    "Trigger": Sentence("spotify_trigger_not_found", "Trigger '{id}' not found"),
    "Venue": Sentence("pad_set_not_found", "Set of pads '{id}' not found"),
    "Virtual": Sentence("light_not_found", "Light '{id}' not found"),
    "color": Sentence("color_not_found", "Color '{id}' not found"),
    "gradient": Sentence("gradient_not_found", "Gradient '{id}' not found"),
}
# For several ids at once. Only lights are asked for so.
_SEVERAL_NOT_FOUND = Sentence("lights_not_found", "Lights not found: {ids}")
_MANY_NOT_FOUND = Sentence(
    "many_lights_not_found", "Lights not found: {ids} and {more} more"
)
# By the kind that UnknownId is raised with.
_UNKNOWN_ID = {
    "audio input": Sentence(
        "audio_input_id_unknown", "No audio input has the id '{id}'"
    ),
    "color": Sentence("color_id_unknown", "No color has the id '{id}'"),
    "device": Sentence("device_id_unknown", "No device has the id '{id}'"),
    "effect": Sentence("effect_id_unknown", "No effect has the id '{id}'"),
    "gradient": Sentence("gradient_id_unknown", "No gradient has the id '{id}'"),
    "playlist": Sentence("playlist_id_unknown", "No playlist has the id '{id}'"),
    "scene": Sentence("scene_id_unknown", "No scene has the id '{id}'"),
    "pad_set": Sentence("pad_set_id_unknown", "No set of pads has the id '{id}'"),
    "virtual": Sentence("light_id_unknown", "No light has the id '{id}'"),
}


def _with_key(sentences: dict[str, Sentence], kind: str, id: object, said: str) -> Told:
    """The sentence for this kind, or said for a kind that has none."""
    sentence = sentences.get(kind)
    return said if sentence is None else sentence(id=str(id))


class NotFound(LedFxError):
    status: ClassVar[int] = 404
    problem: ClassVar[str] = "not-found"
    title: ClassVar[str] = "Not found"

    named: ClassVar[int] = 10  # ids a plural detail names; the rest are counted

    def __init__(self, kind: str, id: str, *more: str, of_v1: str = "") -> None:
        """of_v1: what v1 and the log call the kind, if not the same."""
        ids = (id, *more)
        names = ", ".join(f"'{i}'" for i in ids[: self.named])
        uncounted = len(ids) - self.named
        missing = f"s not found: {names}" if more else f" '{id}' not found"
        if uncounted > 0:
            missing += f" and {uncounted} more"
        told: Told
        if not more:
            told = _with_key(_NOT_FOUND, kind, id, for_people(kind) + missing)
        elif kind != "Virtual":
            told = for_people(kind) + missing
        elif uncounted > 0:
            told = _MANY_NOT_FOUND(ids=names, more=uncounted)
        else:
            told = _SEVERAL_NOT_FOUND(ids=names)
        super().__init__(told, with_ids=(of_v1 or kind) + missing)
        self.kind = kind
        self.id = id
        self.ids = ids
        self.of_v1 = of_v1

    def one_by_one(self) -> "list[NotFound]":
        """Each of several that are missing."""
        return [NotFound(self.kind, id) for id in self.ids]

    def __reduce__(self):
        return partial(type(self), of_v1=self.of_v1), (self.kind, *self.ids)


class Conflict(LedFxError):
    status: ClassVar[int] = 409
    problem: ClassVar[str] = "conflict"
    title: ClassVar[str] = "Conflict"


class InUse(Conflict):
    """Only one can have what was asked for, and the {kind} holder_id has it.
    The detail names it for people."""

    def __init__(
        self,
        detail: Told,
        kind: str,
        holder_id: str,
        *,
        loc: tuple[str | int, ...] = (),
        with_ids: str | None = None,
    ) -> None:
        super().__init__(detail, loc=loc, with_ids=with_ids)
        self.kind = kind
        self.holder_id = holder_id

    def __reduce__(self) -> tuple[object, ...]:
        again = partial(type(self), with_ids=str(self))
        return again, (self.told, self.kind, self.holder_id), self.__dict__


class Invalid(LedFxError):
    status: ClassVar[int] = 422
    problem: ClassVar[str] = "validation"
    title: ClassVar[str] = "Validation failed"


class UnknownId(Invalid, ValueError):
    """A request refers to a {kind} by an id that none has. (A path with such an
    id is NotFound.) A ValueError too, so that a pydantic validator can raise it."""

    def __init__(
        self,
        kind: str,
        id: object,
        *,
        loc: tuple[str | int, ...] = (),
        with_ids: str | None = None,
    ) -> None:
        missing = f"has the id {id!r}"
        super().__init__(
            _with_key(_UNKNOWN_ID, kind, id, f"No {for_people(kind)} {missing}"),
            loc=loc,
            with_ids=f"No {kind} {missing}" if with_ids is None else with_ids,
        )
        self.kind = kind
        self.id = id

    def __reduce__(self):
        again = partial(type(self), with_ids=str(self))
        return again, (self.kind, self.id), self.__dict__


def told_by(problem: "ErrorDetails") -> Told:
    """What one of pydantic's errors tells people, without the "Value error, "
    that pydantic puts before the text of a validator."""
    raised = problem.get("ctx", {}).get("error")
    return told_in(raised) if isinstance(raised, ValueError) else problem["msg"]


@dataclass(frozen=True)
class FieldError:
    """What one of pydantic's errors says, as API v2 answers it."""

    told: Told
    # The key of the sentence, or else pydantic's name for the error.
    type: str
    params: Mapping[str, MessageValue]


# What pydantic calls error is an exception, or the text of one.
_NOT_FOR_CLIENTS = ("error", "class_name")


def field_error(problem: "ErrorDetails") -> FieldError:
    told = told_by(problem)
    if isinstance(told, Message):
        return FieldError(told, told.key, told.values)
    values = {
        name: _message_value(value)
        for name, value in problem.get("ctx", {}).items()
        if name not in _NOT_FOR_CLIENTS
    }
    return FieldError(told, problem["type"], values)


def as_pydantic(told: Told) -> PydanticCustomError:
    """told as an error of pydantic's: for InitErrorDetails, or to raise where v1
    shows it without pydantic's "Value error, ". told_by finds the key in it."""
    return PydanticCustomError(
        "value_error", "{told}", {"told": str(told), "error": BadValue(told)}
    )


def _message_value(value: object) -> MessageValue:
    if isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple, set, frozenset)):
        return ", ".join(map(str, value))
    return str(value)


def told_in(error: Exception) -> Told:
    """What error tells people: with its key, if it has one. Not for an exception
    whose text could have a login in it."""
    return error.told if isinstance(error, (LedFxError, BadValue)) else str(error)


_UNKNOWN_TYPE = {
    "device": Sentence("device_type_unknown", "Unknown device type: {type}"),
    "effect": Sentence("effect_type_unknown", "Unknown effect type: {type}"),
    "integration": Sentence(
        "integration_type_unknown", "Unknown integration type: {type}"
    ),
}


def unknown_type(kind: str, type_id: str) -> Message:
    """What to say when there is no such type of a device, an effect or an
    integration."""
    return _UNKNOWN_TYPE[kind](type=type_id)


class RefusedSetting(Invalid):
    """A setting of an effect that its type refuses: the first problem that
    pydantic found. str() is pydantic's own text, for v1."""

    # Where the settings are in a request.
    AT: ClassVar[tuple[str, ...]] = ("body", "config")

    def __init__(self, first: "ErrorDetails") -> None:
        super().__init__(
            told_by(first),
            loc=(*self.AT, *first["loc"]),
            with_ids=first["msg"],
        )
        self.first = first

    @override
    def __reduce__(self):
        return type(self), (self.first,)


class Unavailable(LedFxError):
    """A part of LedFx, or of this computer, can't be used now. told says so in a
    whole sentence. feature and reason are for v1 and the log, in English: reason can
    be an error's own text, which told never has in it."""

    status: ClassVar[int] = 503
    problem: ClassVar[str] = "unavailable"
    title: ClassVar[str] = "Unavailable"

    def __init__(
        self, feature: str, reason: str | None = None, *, told: Message
    ) -> None:
        english = f"{feature} is not available"
        if reason is not None:
            english = f"{english}: {reason}"
        super().__init__(told, with_ids=english)
        self.feature = feature
        self.reason = reason

    def __reduce__(self):
        again = partial(type(self), told=self.message)
        return again, (self.feature, self.reason)


class NotReady(LedFxError):
    """What was asked can't be done now, and may work later: a device does not
    answer. The detail says why."""

    status: ClassVar[int] = Unavailable.status
    problem: ClassVar[str] = Unavailable.problem
    title: ClassVar[str] = Unavailable.title


class NeedsPairing(LedFxError):
    """The device lets LedFx in only once someone has pressed its button. The
    detail tells them what to do."""

    status: ClassVar[int] = 409
    problem: ClassVar[str] = "needs-pairing"
    title: ClassVar[str] = "Needs pairing"


# Refusals of a device's settings. They are ValueErrors too, for the callers
# that only need to know that LedFx refused: v1, and the searches that add what
# they find.


class RefusedConfig(Invalid, ValueError):
    """Settings a device can't work with: the named one, or all of them
    together. bad_answer: see OddReply, when the device's answer told."""

    def __init__(
        self,
        detail: Told,
        *,
        setting: str | None = None,
        bad_answer: "ValidationError | None" = None,
        with_ids: str | None = None,
    ) -> None:
        loc = ("body", "config")
        super().__init__(
            detail,
            loc=loc if setting is None else (*loc, setting),
            with_ids=with_ids,
        )
        self.setting = setting
        self.bad_answer = bad_answer


class AddressInUse(InUse, ValueError):
    """Another device already gets data where this one would."""


class SafeMode(LedFxError):
    status: ClassVar[int] = 409
    problem: ClassVar[str] = "safe-mode"
    title: ClassVar[str] = "Safe mode"

    def __init__(self, reason: str) -> None:
        """reason: why LedFx is in safe mode, for v1 and the log. Clients of v2
        have it from GET /system."""
        super().__init__(
            Message(
                "safe_mode_saves_nothing",
                "LedFx is in safe mode, so it won't save any changes",
            ),
            with_ids=f"Config changes are disabled in safe mode: {reason}",
        )
        self.reason = reason

    def __reduce__(self):
        return type(self), (self.reason,)


def ensure_writable(ledfx: "LedFxCore") -> None:
    """Raise SafeMode before a change that could never be saved."""
    store = ledfx.config_store
    if store.read_only:
        raise SafeMode(store.error or "config is read-only")
