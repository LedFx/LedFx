"""RFC 9457 problem responses for /api/v2."""

import logging
import secrets
from collections.abc import Mapping
from http import HTTPStatus
from typing import LiteralString, cast

from aiohttp import web
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    ValidatorFunctionWrapHandler,
    WrapValidator,
)
from pydantic_core import (
    ErrorDetails,
    InitErrorDetails,
    PydanticCustomError,
    PydanticKnownError,
    from_json,
)
from pydantic_core.core_schema import ErrorType

from ledfx.api.v2.core.encode import as_json
from ledfx.api.v2.core.message import MessageKey, as_params, message_key
from ledfx.errors import (
    Conflict,
    InUse,
    Invalid,
    LedFxError,
    NotFound,
    RefusedSetting,
    field_error,
)
from ledfx.messages import Message, MessageValue, Told, message_in

_LOGGER = logging.getLogger(__name__)

PROBLEM_PREFIX = "urn:ledfx:problem:"
PROBLEM_MEDIA_TYPE = "application/problem+json"

# Titles for the problems aiohttp and the framework raise. Keys are the problem
# type suffixes (urn:ledfx:problem:<suffix>).
_TITLES = {
    "malformed": "Malformed request",
    "forbidden": "Forbidden",
    "method-not-allowed": "Method not allowed",
    "too-large": "Too large",
    "unsupported-media-type": "Unsupported media type",
    "rate-limited": "Rate limited",
    # The domain errors carry their own.
    **{
        error.problem: error.title
        for error in (LedFxError, NotFound, Conflict, Invalid)
    },
}
_HTTP_SUFFIXES = {
    400: "malformed",
    404: "not-found",
    405: "method-not-allowed",
    413: "too-large",
    415: "unsupported-media-type",
    429: "rate-limited",
}


class ProblemDetailError(BaseModel):
    model_config = ConfigDict(extra="forbid")

    loc: list[str | int]
    msg: str = Field(
        description="What is wrong, for people, in English. Its wording can change"
    )
    type: str = Field(
        description="What is wrong, for programs. A later LedFx can add types"
    )
    params: dict[str, MessageValue] = Field(
        default_factory=dict,
        description="The values in msg by name, such as the limit",
    )


class InUseBy(BaseModel):
    """What has the thing that only one can have."""

    model_config = ConfigDict(extra="forbid")

    kind: str = Field(description='What it is, such as "device" or "virtual"')
    id: str


class Problem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str
    title: str
    status: int
    detail: str = Field(
        description="What went wrong, for people, in English. Its wording can change"
    )
    instance: str
    message: MessageKey | None = Field(
        None,
        description="Which sentence detail is. Missing when it has no key yet",
    )
    errors: list[ProblemDetailError] | None = None
    in_use_by: InUseBy | None = Field(
        None,
        description="In a 409 for something that is in use, such as a name or "
        "an address: what uses it",
    )


class ProblemError(Exception):
    """Raised by the framework for a problem it has already classified. The
    title goes with the suffix."""

    def __init__(
        self,
        status: int,
        suffix: str,
        detail: Told,
        errors: list[ProblemDetailError] | None = None,
    ) -> None:
        super().__init__(str(detail))
        self.status = status
        self.suffix = suffix
        self.title = _TITLES[suffix]
        self.detail = str(detail)
        self.told = detail
        self.errors = errors


def new_instance() -> str:
    """A request id for Problem.instance and the log line: req- + 8 hex."""
    return f"req-{secrets.token_hex(4)}"


def _again(error: ErrorDetails) -> str | PydanticCustomError:
    """What raises error once more. By its type if that is pydantic's: msg is then
    written for JSON, and doesn't name a class of LedFx's."""
    type_ = error["type"]
    values = error.get("ctx")
    try:
        PydanticKnownError(cast("ErrorType", type_), values)
    except (KeyError, TypeError):  # a type of LedFx's, or it lacks pydantic's values
        return PydanticCustomError(
            cast("LiteralString", type_), cast("LiteralString", error["msg"]), values
        )
    return type_


def _without_model_in_loc(
    value: object, one_of: ValidatorFunctionWrapHandler
) -> object:
    """pydantic's loc begins with the model of the union, such as "trigger" for
    {"type": "trigger"}. That is no place in what the client sent."""
    if not isinstance(value, dict):
        raise PydanticKnownError("dict_type")
    try:
        return one_of(value)
    except ValidationError as err:
        errors: list[InitErrorDetails] = [
            {
                "type": _again(error),
                "loc": error["loc"][1:],
                "input": error["input"],
                "ctx": error.get("ctx", {}),
            }
            for error in err.errors(include_url=False)
        ]
        raise ValidationError.from_exception_data(err.title, errors) from None


# Of a request's union with a discriminator: put it behind that. The models then get
# Python objects, so strict refuses a list for a tuple or a set, and a text for a date.
LOC_WITHOUT_MODEL = WrapValidator(_without_model_in_loc)


def validation_errors(
    err: ValidationError, prefix: tuple[str | int, ...] = ()
) -> list[ProblemDetailError]:
    """pydantic's errors as Problem errors, each loc prefixed (e.g. "body").
    Inputs are left out: they can be large, and the client sent them."""
    return [
        _pydantic_error(e, prefix)
        for e in err.errors(include_url=False, include_input=False)
    ]


def _pydantic_error(
    error: ErrorDetails, prefix: tuple[str | int, ...]
) -> ProblemDetailError:
    found = field_error(error)
    return ProblemDetailError(
        loc=[*prefix, *error["loc"]],
        msg=str(found.told),
        type=found.type,
        params=as_params(found.params),
    )


def _error_at(
    loc: list[str | int], told: Told, type_without_key: str
) -> ProblemDetailError:
    """What LedFx itself says about a field: its type is the sentence's key."""
    message = message_in(told)
    return ProblemDetailError(
        loc=loc,
        msg=str(told),
        type=type_without_key if message is None else message.key,
        params={} if message is None else as_params(message.values),
    )


def not_permitted(*loc: str) -> ProblemDetailError:
    """A field, a part of a form or a query parameter that the route doesn't have."""
    return ProblemDetailError(
        loc=[*loc], msg="Extra inputs are not permitted", type="extra_forbidden"
    )


MAX_PROBLEM_ERRORS = 100  # a big body must not make a bigger response


def validation_problem(errors: list[ProblemDetailError]) -> ProblemError:
    if len(errors) <= MAX_PROBLEM_ERRORS:
        detail = Message(
            "values_not_valid", "{count} invalid value(s)", count=len(errors)
        )
    else:
        detail = Message(
            "too_many_values_not_valid",
            "{count} invalid value(s) (first {shown} of {count} errors)",
            count=len(errors),
            shown=MAX_PROBLEM_ERRORS,
        )
    return ProblemError(422, "validation", detail, errors[:MAX_PROBLEM_ERRORS])


def refused_at(loc: list[str | int], told: Message) -> ProblemError:
    """A 422 for one field."""
    return validation_problem([_error_at(loc, told, told.key)])


_BODY_NOT_JSON = Message("body_not_json", "The request body is not valid JSON")


def json_body(raw: bytes, not_json: Message = _BODY_NOT_JSON) -> object:
    """Parse a request body, or a websocket message. Invalid JSON, absurd nesting
    and NaN or Infinity (which the JSON standard lacks and a typed contract cannot
    hold) are a 400."""
    try:
        return from_json(raw, allow_inf_nan=False)
    except ValueError:
        raise ProblemError(400, "malformed", not_json) from None


def _problem(
    status: int,
    suffix: str,
    title: str,
    detail: Told,
    instance: str,
    errors: list[ProblemDetailError] | None = None,
    in_use_by: InUseBy | None = None,
) -> Problem:
    return Problem(
        type=PROBLEM_PREFIX + suffix,
        title=title,
        status=status,
        detail=str(detail),
        instance=instance,
        message=message_key(detail),
        errors=errors,
        in_use_by=in_use_by,
    )


# What the web server refuses by itself, by HTTP status.
_OF_THE_SERVER: dict[int, Told] = {
    404: Message("api_path_unknown", "The API has nothing at this path."),
    405: Message("request_method_not_allowed", "This path doesn't allow this method."),
    413: Message("request_too_large", "The request is too large."),
}


def problem_for(exc: BaseException, instance: str) -> Problem:
    """Any exception as a Problem."""
    if isinstance(exc, ProblemError):
        return _problem(
            exc.status, exc.suffix, exc.title, exc.told, instance, exc.errors
        )
    if isinstance(exc, LedFxError):
        errors = None
        if isinstance(exc, RefusedSetting):
            errors = [_pydantic_error(exc.first, exc.AT)]
        elif exc.loc and exc.status == 422:
            errors = [_error_at(list(exc.loc), exc.told, exc.problem)]
        elif isinstance(exc, NotFound) and len(exc.ids) > 1:
            # The detail names only the first few; each id is listed here.
            errors = [
                _error_at([], missing.told, missing.problem)
                for missing in exc.one_by_one()[:MAX_PROBLEM_ERRORS]
            ]
        in_use_by = None
        if isinstance(exc, InUse):
            in_use_by = InUseBy(kind=exc.kind, id=exc.holder_id)
        return _problem(
            exc.status, exc.problem, exc.title, exc.told, instance, errors, in_use_by
        )
    # A ValidationError is not mapped: the binder reports request errors itself,
    # so one reaching here is the server's own (stored config, a built model)
    # and falls through to the logged 500.
    if isinstance(exc, web.HTTPException):
        # An HTTP status not in _HTTP_SUFFIXES keeps its code and its standard
        # phrase as the title, and borrows the nearest suffix; add a row to
        # _HTTP_SUFFIXES when v2 raises one.
        if exc.status in _HTTP_SUFFIXES:
            suffix = _HTTP_SUFFIXES[exc.status]
            title = _TITLES[suffix]
        else:
            suffix = "malformed" if exc.status < 500 else "internal"
            title = HTTPStatus(exc.status).phrase
        detail = _OF_THE_SERVER.get(exc.status, exc.reason)
        return _problem(exc.status, suffix, title, detail, instance)
    internal = Message("internal_error", "Internal error")
    return _problem(500, "internal", _TITLES["internal"], internal, instance)


def logged_problem(exc: BaseException, what: str) -> Problem:
    """The Problem for what (a request, a job) that failed with exc. The
    server's own failure is logged, with the instance that the client sees."""
    problem = problem_for(exc, new_instance())
    if problem.status == 503:  # expected: a device is off, or a library is missing
        # str(exc) can say more than the client gets: Unavailable's reason.
        _LOGGER.warning("v2 %s: %s [%s]", what, exc, problem.instance)
    elif problem.status >= 500:
        _LOGGER.error("v2 %s failed [%s]", what, problem.instance, exc_info=exc)
    return problem


def problem_headers(exc: BaseException) -> dict[str, str]:
    """Headers a Problem must keep from the exception: Allow on a 405."""
    if isinstance(exc, web.HTTPMethodNotAllowed):
        return {"Allow": exc.headers["Allow"]}
    return {}


def problem_response(
    problem: Problem, headers: Mapping[str, str] | None = None
) -> web.Response:
    return web.Response(
        status=problem.status,
        body=as_json(problem.model_dump(mode="json", exclude_none=True)),
        content_type=PROBLEM_MEDIA_TYPE,
        charset="utf-8",
        headers=headers,
    )
