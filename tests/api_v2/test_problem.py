"""The mapping from exceptions to RFC 9457 problems."""

import json
import re
from collections.abc import Iterator, Mapping, Sequence
from typing import Annotated, Literal

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    PlainValidator,
    TypeAdapter,
    ValidationError,
)
from pydantic_core import PydanticCustomError

from ledfx.api.v2.core.app import BOUND_ROUTES_KEY
from ledfx.api.v2.core.live import LIVE_KEY
from ledfx.api.v2.core.message import MessageKey, message_key
from ledfx.api.v2.core.partial import PatchValidationError
from ledfx.api.v2.core.problem import (
    LOC_WITHOUT_MODEL,
    MAX_PROBLEM_ERRORS,
    PROBLEM_PREFIX,
    InUseBy,
    Problem,
    ProblemDetailError,
    ProblemError,
    logged_problem,
    new_instance,
    problem_for,
    problem_headers,
    problem_response,
    validation_errors,
    validation_problem,
)
from ledfx.configuration.fields import LiveIds
from ledfx.errors import (
    Conflict,
    InUse,
    Invalid,
    LedFxError,
    NotFound,
    RefusedConfig,
    SafeMode,
    Unavailable,
)
from ledfx.messages import Message
from ledfx.names import NameInUse
from tests.test_utilities.logged import logged
from tests.test_utilities.sentences import key_of

INTERNAL_ERROR = MessageKey(key="internal_error", params={})
FIRST_100_OF_250 = MessageKey(
    key="too_many_values_not_valid", params={"count": 250, "shown": 100}
)


class _Body(BaseModel):
    count: int


def _refuse(speed: int) -> int:
    raise ValueError("Too fast")


def _not_a_color(value: str) -> str:
    raise RefusedConfig(Message("color_not_valid", "No {value} here", value=value))


def _validation_error() -> ValidationError:
    with pytest.raises(ValidationError) as info:
        _Body.model_validate({"count": "many"})
    return info.value


@pytest.mark.parametrize(
    ("exc", "status", "suffix", "key"),
    [
        (NotFound("Virtual", "kitchen"), 404, "not-found", "light_not_found"),
        (Conflict("Preset is built in"), 409, "conflict", None),
        (Invalid("Bad segment"), 422, "validation", None),
        (
            Unavailable("Ping", told=Message("no_ping", "Not a single ping")),
            503,
            "unavailable",
            "no_ping",
        ),
        (SafeMode("on a whim"), 409, "safe-mode", "safe_mode_saves_nothing"),
    ],
)
def test_domain_errors_keep_status_suffix_and_detail(
    exc: LedFxError, status: int, suffix: str, key: str | None
) -> None:
    problem = problem_for(exc, "req-00000000")
    assert problem.status == status
    assert problem.type == PROBLEM_PREFIX + suffix
    assert problem.title == exc.title
    assert problem.detail == exc.detail
    assert key_of(exc.told) == key
    assert problem.message == message_key(exc.told)
    assert problem.instance == "req-00000000"
    assert problem.errors is None


def test_a_problem_does_not_say_why_ledfx_is_in_safe_mode() -> None:
    problem = problem_for(SafeMode("on a whim"), "req-1")
    assert "whim" not in problem.model_dump_json()


def test_many_missing_ids_are_capped_in_the_detail_and_listed_in_errors() -> None:
    ids = [f"v{i}" for i in range(150)]
    problem = problem_for(NotFound("Virtual", *ids), "req-1")
    named = ", ".join(f"'v{i}'" for i in range(10))
    assert problem.message == MessageKey(
        key="many_lights_not_found", params={"ids": named, "more": 140}
    )
    assert problem.errors is not None
    assert [(e.type, e.params) for e in problem.errors] == [
        ("light_not_found", {"id": f"v{i}"}) for i in range(MAX_PROBLEM_ERRORS)
    ]


def test_invalid_with_a_loc_names_it_in_errors() -> None:
    problem = problem_for(Invalid("Too long", loc=("body", "name")), "req-1")
    assert problem.errors == [
        ProblemDetailError(loc=["body", "name"], msg="Too long", type="validation")
    ]


def test_a_sentence_with_a_key_brings_the_key_and_its_values() -> None:
    error = Conflict(Message("too_soft", "{name} is too soft", name="Sofa"))
    problem = problem_for(error, "req-1")
    assert problem.detail == "Sofa is too soft"
    assert problem.message == MessageKey(key="too_soft", params={"name": "Sofa"})
    assert problem_for(Conflict("Busy"), "req-1").message is None


def test_a_field_error_has_the_key_as_its_type_and_the_values() -> None:
    too_long = Message("name_too_long", "At most {limit} characters", limit=80)
    problem = problem_for(Invalid(too_long, loc=("body", "name")), "req-1")
    assert problem.errors == [
        ProblemDetailError(
            loc=["body", "name"],
            msg="At most 80 characters",
            type="name_too_long",
            params={"limit": 80},
        )
    ]


def test_a_field_error_of_pydantic_has_the_limit() -> None:
    class _Bounded(BaseModel):
        blur: Annotated[float, Field(le=10)]
        way: Literal["left", "right"]
        color: Annotated[str, AfterValidator(_not_a_color)]
        speed: Annotated[int, AfterValidator(_refuse)]

    body: dict[str, object] = {"blur": 11, "way": "up", "color": "x", "speed": 1}
    with pytest.raises(ValidationError) as info:
        _Bounded.model_validate(body)
    assert [(e.type, e.params) for e in validation_errors(info.value)] == [
        ("less_than_equal", {"le": 10}),
        ("literal_error", {"expected": "'left' or 'right'"}),
        ("color_not_valid", {"value": "x"}),
        # An exception's text is never a value.
        ("value_error", {}),
    ]


def test_a_value_may_hold_half_an_emoji() -> None:
    cut = Message("too_soft", "{name} is too soft", name="Sofa \ud83d")
    for error in (Conflict(cut), Invalid(cut, loc=("body", "name"))):
        response = problem_response(problem_for(error, "req-1"))
        assert isinstance(response.body, bytes)
        assert json.loads(response.body)["message"]["params"] == {"name": "Sofa ?"}


def test_what_is_in_use_names_its_holder() -> None:
    error = InUse("Taken", "pad_set", "stage")
    problem = problem_for(error, "req-1")
    assert (problem.status, problem.detail) == (409, "Taken")
    assert problem.in_use_by == InUseBy(kind="pad_set", id="stage")
    assert problem_for(Conflict("Busy"), "req-1").in_use_by is None


def test_validation_problem_is_422_with_pydantic_errors_and_no_input() -> None:
    problem = problem_for(
        validation_problem(validation_errors(_validation_error())), "req-1"
    )
    assert problem.status == 422
    assert problem.type == PROBLEM_PREFIX + "validation"
    assert problem.message == MessageKey(key="values_not_valid", params={"count": 1})
    assert problem.errors is not None
    assert [e.loc for e in problem.errors] == [["count"]]
    assert problem.errors[0].type == "int_parsing"
    assert "many" not in problem.model_dump_json()


def test_an_escaped_validation_error_is_a_500_without_field_names() -> None:
    problem = problem_for(_validation_error(), "req-1")
    assert problem.status == 500
    assert problem.message == INTERNAL_ERROR
    assert problem.errors is None
    assert "count" not in problem.model_dump_json()


def test_a_validators_reason_stands_alone_and_calls_a_virtual_a_light() -> None:
    class Settings(BaseModel):
        mask: Annotated[str, AfterValidator(LiveIds("virtual", list))]
        speed: Annotated[int, AfterValidator(_refuse)]

    with pytest.raises(ValidationError) as refused:
        Settings.model_validate({"mask": "ghost", "speed": 1})
    mask, speed = validation_errors(refused.value)
    assert (mask.type, mask.params) == ("light_id_unknown", {"id": "ghost"})
    assert speed.msg == "Too fast"  # without pydantic's "Value error, "


def _json_object(value: object) -> object:
    """Refuses with pydantic's name for it, but without its values."""
    if not isinstance(value, dict):
        raise PydanticCustomError("model_type", "No object")
    return value


class _Place(BaseModel):
    x: int


class _Solid(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["solid"]
    solid: list[int] = []
    color: Annotated[str, AfterValidator(_not_a_color)] = "red"
    way: Literal["up", "down"] = "up"
    speed: Annotated[int, AfterValidator(_refuse)] = 1
    place: _Place = _Place(x=1)
    config: Annotated[object, PlainValidator(_json_object)] = {}


class _Dots(BaseModel):
    type: Literal["dots"]
    count: int


_Node = Annotated[_Solid | _Dots, Field(discriminator="type")]
_AS_PYDANTIC = TypeAdapter(list[_Node])
_WITHOUT_MODEL = TypeAdapter(list[Annotated[_Node, LOC_WITHOUT_MODEL]])


@pytest.mark.parametrize(
    ("node", "loc", "type_"),
    [
        ({"type": "dots", "count": "many"}, ["count"], "int_type"),
        ({"type": "dots"}, ["count"], "missing"),
        ({"type": "lines"}, [], "union_tag_invalid"),
        ({"type": "{tag} {tag}"}, [], "union_tag_invalid"),
        ({}, [], "union_tag_not_found"),
        (None, [], "dict_type"),
        ({"type": "solid", "solid": 1}, ["solid"], "list_type"),
        ({"type": "solid", "solid": [1, "x"]}, ["solid", 1], "int_type"),
        ({"type": "solid", "dots": 1}, ["dots"], "extra_forbidden"),
        ({"type": "solid", "way": "left"}, ["way"], "literal_error"),
        ({"type": "solid", "color": "x"}, ["color"], "color_not_valid"),
        ({"type": "solid", "speed": 1}, ["speed"], "value_error"),
        ({"type": "solid", "place": None}, ["place"], "model_type"),
        ({"type": "solid", "config": None}, ["config"], "model_type"),
    ],
)
def test_the_model_of_a_union_is_not_in_a_loc(
    node: dict[str, object] | None, loc: list[str | int], type_: str
) -> None:
    """A loc is a place in what was sent. The rest of the error is pydantic's."""
    sent = json.dumps([{"type": "dots", "count": 1}, node])
    with pytest.raises(ValidationError) as as_pydantic:
        _AS_PYDANTIC.validate_json(sent, strict=True)
    with pytest.raises(ValidationError) as without_model:
        _WITHOUT_MODEL.validate_json(sent, strict=True)
    [theirs] = validation_errors(as_pydantic.value)
    [ours] = validation_errors(without_model.value)
    assert (ours.loc, ours.type) == ([1, *loc], type_)
    assert ours == theirs.model_copy(update={"loc": ours.loc})


def _unions_with_the_model_in_loc(
    schema: object, *, without: bool = False
) -> Iterator[object]:
    """Of a schema of pydantic's core, those with a discriminator."""
    if isinstance(schema, Mapping):  # also of a model that is built on first use
        discriminator = schema.get("discriminator")
        # A function chooses the type of a JsonValue, which refuses nothing.
        is_one = schema.get("type") == "tagged-union" and isinstance(discriminator, str)
        if is_one and not without:
            yield discriminator
        function = schema.get("function")
        without = (
            isinstance(function, dict)
            and function.get("function") is LOC_WITHOUT_MODEL.func
        )
        for name, part in schema.items():
            if name != "json_schema_input_schema":  # only for the documents
                yield from _unions_with_the_model_in_loc(part, without=without)
    elif isinstance(schema, Sequence) and not isinstance(schema, str):
        for part in schema:
            yield from _unions_with_the_model_in_loc(part)


async def test_no_union_of_a_request_puts_its_model_in_a_loc(
    v2_client: TestClient[web.Request, web.Application],
) -> None:
    bodies: dict[str, object] = {}
    for route in v2_client.app[BOUND_ROUTES_KEY]:
        if route.patch_model is not None:
            bodies[route.operation_id] = TypeAdapter(route.patch_model).core_schema
        elif route.body_adapter is not None:
            bodies[route.operation_id] = route.body_adapter.core_schema
    for handler in v2_client.app[LIVE_KEY].handlers:
        bodies[handler.message_type] = TypeAdapter(handler.model).core_schema
    assert {"create_scene", "update_config", "send_client_message"} <= set(bodies)
    found = {
        name: unions
        for name, schema in bodies.items()
        if (unions := list(_unions_with_the_model_in_loc(schema)))
    }
    assert found == {}


def test_validation_errors_prefixes_locs() -> None:
    errors = validation_errors(_validation_error(), ("body", "config"))
    assert [e.loc for e in errors] == [["body", "config", "count"]]


@pytest.mark.parametrize(
    ("exc", "status", "suffix"),
    [
        (web.HTTPBadRequest(), 400, "malformed"),
        (web.HTTPNotFound(), 404, "not-found"),
        (web.HTTPMethodNotAllowed("PUT", ["GET"]), 405, "method-not-allowed"),
        (web.HTTPRequestEntityTooLarge(max_size=1, actual_size=2), 413, "too-large"),
        (web.HTTPUnsupportedMediaType(), 415, "unsupported-media-type"),
        (web.HTTPTooManyRequests(), 429, "rate-limited"),
        (web.HTTPForbidden(), 403, "malformed"),
        (web.HTTPServiceUnavailable(), 503, "internal"),
    ],
)
def test_http_exceptions_keep_their_status(
    exc: web.HTTPException, status: int, suffix: str
) -> None:
    problem = problem_for(exc, "req-1")
    assert (problem.status, problem.type) == (status, PROBLEM_PREFIX + suffix)
    keys = {
        404: "api_path_unknown",
        405: "request_method_not_allowed",
        413: "request_too_large",
    }
    if status in keys:
        assert problem.message is not None
        assert problem.message.key == keys[status]
    else:
        assert problem.detail == exc.reason


def test_unlisted_http_statuses_are_titled_by_their_standard_phrase() -> None:
    forbidden = problem_for(web.HTTPForbidden(), "req-1")
    assert forbidden.title == "Forbidden"
    unavailable = problem_for(web.HTTPServiceUnavailable(), "req-1")
    assert unavailable.title == "Service Unavailable"
    # A listed one has the title of LedFx's own error.
    assert problem_for(web.HTTPNotFound(), "req-1").title == NotFound.title


def test_method_not_allowed_keeps_the_allow_header() -> None:
    exc = web.HTTPMethodNotAllowed("PUT", ["GET", "POST"])
    assert problem_headers(exc) == {"Allow": "GET,POST"}
    assert problem_headers(web.HTTPNotFound()) == {}


def test_problem_error_passes_through() -> None:
    errors = [ProblemDetailError(loc=["query", "n"], msg="bad", type="int_parsing")]
    exc = ProblemError(422, "validation", "1 bad", errors)
    problem = problem_for(exc, "req-1")
    assert (problem.status, problem.detail, problem.errors) == (422, "1 bad", errors)


def test_anything_else_is_500_without_the_exception_text() -> None:
    problem = problem_for(RuntimeError("secret path /home/x"), "req-1")
    assert problem.status == 500
    assert problem.type == PROBLEM_PREFIX + "internal"
    assert problem.message == INTERNAL_ERROR
    assert "secret" not in problem.model_dump_json()


def test_instance_ids_are_req_plus_8_hex() -> None:
    ids = {new_instance() for _ in range(20)}
    assert all(re.fullmatch(r"req-[0-9a-f]{8}", i) for i in ids)
    assert len(ids) > 1


def test_problem_response_is_problem_json_without_null_errors() -> None:
    problem = Problem(
        type=PROBLEM_PREFIX + "not-found",
        title="Lost",
        status=404,
        detail="x",
        instance="req-1",
    )
    response = problem_response(problem, {"Allow": "GET"})
    assert response.status == 404
    assert response.content_type == "application/problem+json"
    assert response.headers["Allow"] == "GET"
    assert json.loads(response.text or "") == {
        "type": "urn:ledfx:problem:not-found",
        "title": "Lost",
        "status": 404,
        "detail": "x",
        "instance": "req-1",
    }


def test_a_problem_may_quote_a_name_with_half_an_emoji() -> None:
    error = NameInUse("preset", "fire", "Fire \ud83d")
    response = problem_response(problem_for(error, "req-1"))
    assert isinstance(response.body, bytes)
    assert json.loads(response.body)["detail"] == error.detail


def test_a_problem_lists_at_most_100_errors() -> None:
    class _Many(BaseModel):
        items: list[int]

    with pytest.raises(ValidationError) as info:
        _Many.model_validate({"items": ["x"] * 250})
    problem = validation_problem(validation_errors(info.value, ("body",)))
    assert problem.errors is not None
    assert len(problem.errors) == 100
    assert message_key(problem.told) == FIRST_100_OF_250


def test_a_patch_validation_problem_lists_at_most_100_errors() -> None:
    errors = [
        ProblemDetailError(loc=["body", str(i)], msg="bad", type="x")
        for i in range(250)
    ]
    problem = PatchValidationError(errors, None)
    assert problem.status == 422
    assert problem.errors is not None
    assert len(problem.errors) == 100
    assert message_key(problem.told) == FIRST_100_OF_250


def test_the_log_has_the_reason_that_the_client_does_not_get(
    caplog: pytest.LogCaptureFixture,
) -> None:
    told = Message("nobody_home", "Nobody is home.")
    error = Unavailable("Visiting", "[Errno 101]", told=told)
    assert logged_problem(error, "GET /x").detail == str(told)
    [line] = logged(caplog, "ledfx.api.v2.core.problem")
    assert "Visiting" in line.getMessage()
    assert "[Errno 101]" in line.getMessage()
