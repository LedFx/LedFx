"""Domain errors raised by managers; v1 and v2 map them to HTTP responses."""

from functools import partial
from typing import TYPE_CHECKING, ClassVar

if TYPE_CHECKING:
    from pydantic import ValidationError
    from pydantic_core import ErrorDetails

    from ledfx.core import LedFxCore


# People call a virtual a light, a venue its pads, an asset a picture, and a hub what
# it is. v2 says so to them; v1 and the log don't.
_FOR_PEOPLE = {
    "virtual": "light",
    "Virtual": "Light",
    "venue": "set of pads",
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
    virtual."""

    status: ClassVar[int] = 500
    problem: ClassVar[str] = "internal"
    title: ClassVar[str] = "Internal error"

    def __init__(
        self,
        detail: str,
        *,
        loc: tuple[str | int, ...] = (),
        with_ids: str | None = None,
    ) -> None:
        super().__init__(detail if with_ids is None else with_ids)
        self.detail = detail
        self.loc = loc


class NotFound(LedFxError):
    status: ClassVar[int] = 404
    problem: ClassVar[str] = "not-found"
    title: ClassVar[str] = "Not found"

    named: ClassVar[int] = 10  # ids a plural detail names; the rest are counted

    def __init__(self, kind: str, id: str, *more: str) -> None:
        if more:
            ids = (id, *more)
            names = ", ".join(f"'{i}'" for i in ids[: self.named])
            if len(ids) > self.named:
                names += f" and {len(ids) - self.named} more"
            missing = f"s not found: {names}"
        else:
            missing = f" '{id}' not found"
        super().__init__(for_people(kind) + missing, with_ids=kind + missing)
        self.kind = kind
        self.id = id
        self.ids = (id, *more)

    def __reduce__(self):
        return type(self), (self.kind, *self.ids)


class Conflict(LedFxError):
    status: ClassVar[int] = 409
    problem: ClassVar[str] = "conflict"
    title: ClassVar[str] = "Conflict"


class InUse(Conflict):
    """Only one can have what was asked for, and the {kind} holder_id has it.
    The detail names it for people."""

    def __init__(
        self,
        detail: str,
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
        return again, (self.detail, self.kind, self.holder_id), self.__dict__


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
            f"No {for_people(kind)} {missing}",
            loc=loc,
            with_ids=f"No {kind} {missing}" if with_ids is None else with_ids,
        )
        self.kind = kind
        self.id = id

    def __reduce__(self):
        again = partial(type(self), with_ids=str(self))
        return again, (self.kind, self.id), self.__dict__


def reason_for_people(problem: "ErrorDetails") -> str:
    """What one of pydantic's errors says, without the "Value error, " that
    pydantic puts before the text of a validator."""
    raised = problem.get("ctx", {}).get("error")
    if isinstance(raised, LedFxError):
        return raised.detail
    return str(raised) if isinstance(raised, ValueError) else problem["msg"]


class Unavailable(LedFxError):
    status: ClassVar[int] = 503
    problem: ClassVar[str] = "unavailable"
    title: ClassVar[str] = "Unavailable"

    def __init__(self, feature: str, reason: str | None = None) -> None:
        detail = f"{feature} is not available"
        super().__init__(detail if reason is None else f"{detail}: {reason}")
        self.feature = feature
        self.reason = reason

    def __reduce__(self):
        return type(self), (self.feature, self.reason)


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
        detail: str,
        *,
        setting: str | None = None,
        bad_answer: "ValidationError | None" = None,
    ) -> None:
        loc = ("body", "config")
        super().__init__(detail, loc=loc if setting is None else (*loc, setting))
        self.setting = setting
        self.bad_answer = bad_answer


class AddressInUse(InUse, ValueError):
    """Another device already gets data where this one would."""


class SafeMode(LedFxError):
    status: ClassVar[int] = 409
    problem: ClassVar[str] = "safe-mode"
    title: ClassVar[str] = "Safe mode"

    def __init__(self, reason: str) -> None:
        super().__init__(f"Config changes are disabled in safe mode: {reason}")
        self.reason = reason

    def __reduce__(self):
        return type(self), (self.reason,)


def ensure_writable(ledfx: "LedFxCore") -> None:
    """Raise SafeMode before a change that could never be saved."""
    store = ledfx.config_store
    if store.read_only:
        raise SafeMode(store.error or "config is read-only")
