"""The names in v2 follow docs/developer/api_design.md, as far as a machine can tell.

Each rule finds what breaks it, and that has to be just what its exceptions name.
So a new route that breaks a rule fails here, and so does an exception that nothing
needs any more. After 3.0.0 a path can't change: rather than add an exception, look
for another name.
"""

import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from functools import cache
from itertools import pairwise

import pytest

from ledfx.api.v2.core.registry import build_standalone_spec
from ledfx.configuration.jsonshape import as_dict, as_list
from ledfx.events import Resource

METHODS = ("get", "put", "post", "delete", "patch")
KEBAB_CASE = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
SNAKE_CASE = re.compile(r"[a-z0-9]+(_[a-z0-9]+)*")
VERB_OF = {"patch": "update", "put": "replace", "delete": "delete"}

# There is one of each, of the thing before it or of LedFx.
SINGLETONS = {
    "active-pad",
    "audio",
    "calibration",
    "config",
    "content",
    "crash-report-example",
    "dmx",
    "effect",
    "highlight",
    "image-cache",
    "migration-report",
    "now-playing",
    "osc",
    "playlist-player",
    "problem-recording",
    "removal",
    "support-package",
    "system",
    "test-pattern",
    "thumbnail",
    "update",
    "usage",
    "wled-effect",
}


@dataclass(frozen=True)
class Operation:
    method: str
    path: str
    id: str
    parameters: Mapping[str, dict[str, object]]
    """The schema of each, by its name."""
    body: dict[str, object]
    status: str
    """The first that it answers when all is well."""
    answer: dict[str, object]
    """The schema of what it answers then."""

    @property
    def segments(self) -> list[str]:
        return self.path.strip("/").split("/")

    @property
    def last(self) -> str:
        return self.segments[-1]


@dataclass(frozen=True)
class Api:
    operations: list[Operation]
    components: dict[str, object]

    def resolved(self, schema: dict[str, object]) -> dict[str, object]:
        ref = schema.get("$ref")
        if ref is None:
            return schema
        return as_dict(self.components[str(ref).rpartition("/")[2]])

    def paths(self) -> list[str]:
        return sorted({operation.path for operation in self.operations})


def _schema(message: object) -> dict[str, object]:
    """Of a request's body or of an answer. Empty when that isn't JSON."""
    content = as_dict(as_dict(message).get("content"))
    return as_dict(as_dict(content.get("application/json")).get("schema"))


def _operation(method: str, path: str, spec: dict[str, object]) -> Operation:
    parameters = [as_dict(parameter) for parameter in as_list(spec.get("parameters"))]
    answers = as_dict(spec.get("responses"))
    status = next((status for status in answers if status[0] == "2"), "")
    return Operation(
        method,
        path.removeprefix("/api/v2"),
        str(spec["operationId"]),
        {
            str(parameter["name"]): as_dict(parameter["schema"])
            for parameter in parameters
            if parameter["in"] != "header"
        },
        _schema(spec.get("requestBody")),
        status,
        _schema(answers.get(status)),
    )


def _api(spec: dict[str, object]) -> Api:
    operations = [
        _operation(method, path, as_dict(operation))
        for path, item in as_dict(spec["paths"]).items()
        for method, operation in as_dict(item).items()
        if method in METHODS
    ]
    components = as_dict(as_dict(spec.get("components")).get("schemas"))
    return Api(operations, components)


@cache
def _v2() -> Api:
    return _api(build_standalone_spec())


def _is_parameter(segment: str) -> bool:
    return segment.startswith("{")


def _singular(name: str) -> str:
    return re.sub("(?<=sh)es$|s$", "", name)


def _is_action(operation: Operation, api: Api) -> bool:
    """A POST that isn't on a collection that can be read."""
    others = {other.method for other in api.operations if other.path == operation.path}
    return operation.method == "post" and "get" not in others


# ---- the rules -------------------------------------------------------------


def paths_that_are_not_kebab_case(api: Api) -> Iterator[str]:
    for path in api.paths():
        fixed = [s for s in path.strip("/").split("/") if not _is_parameter(s)]
        if not all(KEBAB_CASE.fullmatch(segment) for segment in fixed):
            yield path


def parameters_that_are_not_snake_case(api: Api) -> Iterator[str]:
    for operation in api.operations:
        for name in operation.parameters:
            if not SNAKE_CASE.fullmatch(name):
                yield f"{operation.id} {name}"


def things_that_are_neither_plural_nor_a_singleton(api: Api) -> Iterator[str]:
    """What is before an id is a collection, also when there is one with its name."""
    for operation in api.operations:
        segments = operation.segments
        for segment, following in zip(segments, [*segments[1:], ""], strict=True):
            if _is_parameter(segment) or segment.endswith("s"):
                continue
            if not following and _is_action(operation, api):
                continue
            if segment not in SINGLETONS or _is_parameter(following):
                yield operation.path


def parameters_that_are_not_called_after_their_item(api: Api) -> Iterator[str]:
    """/effect-drafts/{draft_id}: an id, and the last words of the collection's name."""
    for path in api.paths():
        segments = path.strip("/").split("/")
        for collection, parameter in pairwise(segments):
            if not _is_parameter(parameter):
                continue
            item = _singular(collection).replace("-", "_")
            name = parameter.strip("{}")
            if not (f"_{item}_id".endswith(f"_{name}") and name != "id"):
                yield path


def _collections(path: str) -> list[str]:
    """/as/{a_id}/bs has two: what is before an id, and a plural at the end."""
    segments = path.strip("/").split("/")
    return [
        segment
        for segment, following in zip(segments, [*segments[1:], "{}"], strict=True)
        if _is_parameter(following)
        and not _is_parameter(segment)
        and segment not in SINGLETONS
        and segment.endswith("s")
    ]


def paths_of_more_than_two_collections(api: Api) -> Iterator[str]:
    actions = {each.path for each in api.operations if _is_action(each, api)}
    for path in api.paths():
        things = path.rpartition("/")[0] if path in actions else path
        if len(_collections(things)) > 2:
            yield path


def fixed_words_that_can_be_an_id(api: Api) -> Iterator[str]:
    """/things/word, where /things/{thing_id} would take the word. It may go on:
    /things/word/{other_id}."""
    ids: dict[str, dict[str, object]] = {}
    for operation in api.operations:
        for at, segment in enumerate(operation.segments):
            if _is_parameter(segment):
                parent = "/".join(operation.segments[:at])
                ids[parent] = api.resolved(operation.parameters[segment.strip("{}")])
    for path in api.paths():
        segments = path.strip("/").split("/")
        for at, segment in enumerate(segments):
            item = ids.get("/".join(segments[:at]))
            if item is None or _is_parameter(segment):
                continue
            pattern = item.get("pattern")
            if pattern is None or re.search(str(pattern), segment):
                yield path


def paths_one_letter_apart(api: Api) -> Iterator[str]:
    paths = api.paths()
    for path in paths:
        for at in range(len(path)):
            shorter = path[:at] + path[at + 1 :]
            if shorter in paths:
                yield f"{shorter} {path}"
        for other in paths:
            if other > path and len(other) == len(path):
                changed = [a != b for a, b in zip(path, other, strict=True)]
                if sum(changed) == 1:
                    yield f"{path} {other}"


def operation_ids_without_the_word_for_their_method(api: Api) -> Iterator[str]:
    for operation in api.operations:
        verb = operation.id.partition("_")[0]
        if operation.method == "get":
            is_list = api.resolved(operation.answer).get("type") == "array"
            fits = verb == "list" if is_list else verb in ("get", "list")
        elif operation.method != "post":
            fits = verb == VERB_OF[operation.method]
        elif _is_action(operation, api):
            fits = verb == operation.last.partition("-")[0] or (
                verb == "create" and operation.last.endswith("s")
            )
        else:
            fits = verb == "create"
        if not fits:
            yield operation.id


def _statuses(operation: Operation, api: Api) -> set[str]:
    """What the table of methods allows."""
    if operation.method == "delete":
        return {"204"}
    if operation.method != "post":
        return {"200"}
    if operation.id.startswith("create_") or not _is_action(operation, api):
        return {"201", "202"}
    return {"200", "202", "204"}


def answers_with_another_status_than_their_method_has(api: Api) -> Iterator[str]:
    for operation in api.operations:
        if operation.status not in _statuses(operation, api):
            yield f"{operation.id} {operation.status}"


def puts_of_which_everything_is_optional(api: Api) -> Iterator[str]:
    for operation in api.operations:
        if operation.method == "put":
            body = api.resolved(operation.body)
            kinds = as_list(body.get("oneOf")) or [body]
            if not all(api.resolved(as_dict(kind)).get("required") for kind in kinds):
                yield operation.id


def things_with_both_usage_and_removal(api: Api) -> Iterator[str]:
    for path in api.paths():
        parent, _, last = path.rpartition("/")
        if last == "usage" and f"{parent}/removal" in api.paths():
            yield parent


def resources_that_no_path_is_called_after(api: Api) -> Iterator[str]:
    """The websocket says playlist_player and effect_draft."""
    segments = {segment for path in api.paths() for segment in path.split("/")}
    named = {segment.replace("-", "_") for segment in segments}
    items = named | {_singular(name) for name in named}
    yield from (resource for resource in Resource if resource not in items)


Rule = Callable[[Api], Iterable[str]]

_ACTIVITY = "Work that takes long may be called after its activity"
_PAD = "What people do with a pad: replace_active_pad would say less"
_DOWNLOAD = "A file, which is called after what it is"
_PART = "A part has no id: the setting whose place it takes names it"
_HISTORY = "The effects that a virtual had: 'histories' would be those of many"

# What breaks each rule on purpose, with the reason.


def _is_message_key(schema: object) -> bool:
    """Whether a field's schema is the MessageKey sentence key."""
    schema = as_dict(schema)
    if str(schema.get("$ref", "")).endswith("/MessageKey"):
        return True
    return any(
        _is_message_key(part)
        for key in ("anyOf", "oneOf", "allOf")
        for part in as_list(schema.get(key))
    )


def message_keys_without_their_text(api: Api) -> list[str]:
    """Every MessageKey field has its text field beside it.

    The page matches a sentence key to its text by name only
    (``inLanguage`` in ui/src/lib/api/sentences.ts): ``x_message``
    belongs to ``x``, and a plain ``message`` belongs to the first
    of the text fields listed below that is there. A key named any
    other way is never found, so its sentence stays in English.
    """
    plain_text_fields = (
        "detail",
        "reason",
        "msg",
        "what_to_do",
        "cannot_add",
    )
    problems = []
    for name, schema in sorted(api.components.items()):
        properties = as_dict(as_dict(schema).get("properties"))
        for field, field_schema in sorted(properties.items()):
            if not _is_message_key(field_schema):
                continue
            if field == "message":
                if not any(text in properties for text in plain_text_fields):
                    problems.append(
                        f"{name}.message has no text field beside it "
                        f"(one of {', '.join(plain_text_fields)})"
                    )
            elif field.endswith("_message"):
                text_field = field.removesuffix("_message")
                if text_field not in properties:
                    problems.append(f"{name}.{field} has no {text_field} beside it")
            else:
                problems.append(
                    f"{name}.{field} is a MessageKey whose name the "
                    "page cannot match to a text field"
                )
    return problems


# What breaks each rule on purpose, with the reason.
EXCEPTIONS: dict[Rule, dict[str, str]] = {
    message_keys_without_their_text: {},
    paths_that_are_not_kebab_case: {
        "/asyncapi.json": _DOWNLOAD,
        "/openapi.json": _DOWNLOAD,
    },
    parameters_that_are_not_snake_case: {},
    things_that_are_neither_plural_nor_a_singleton: {
        "/asyncapi.json": _DOWNLOAD,
        "/config/export": "A GET, as a browser downloads it by its address",
        "/discovery/launchpad": _ACTIVITY,
        "/discovery/lifx": _ACTIVITY,
        "/discovery/mqtt": _ACTIVITY,
        "/discovery/music-assistant": _ACTIVITY,
        "/discovery/sendspin": _ACTIVITY,
        "/discovery/wled": _ACTIVITY,
        "/openapi.json": _DOWNLOAD,
        "/virtuals/{virtual_id}/effect-history": _HISTORY,
        "/virtuals/{virtual_id}/effect-history/{effect_id}": _HISTORY,
    },
    parameters_that_are_not_called_after_their_item: {
        "/found-devices/{key}": "What LedFx only found has no id, and says key itself",
        "/schemas/{kind}": "A schema has no id: its kind and its type name it",
        "/schemas/{kind}/{type}": "A schema has no id: its kind and its type name it",
        "/translations/{language}": "A language has a tag, such as de, and no id",
        "/virtuals/{virtual_id}/effect-history/{effect_id}": _HISTORY,
        "/virtuals/{virtual_id}/effect/parts/{part}": _PART,
    },
    paths_of_more_than_two_collections: {},
    fixed_words_that_can_be_an_id: {
        "/effects/validate": "The id of a built-in effect is a word. None is this one: "
        "test_no_built_in_effect_has_a_word_of_a_path_for_its_id",
    },
    paths_one_letter_apart: {},
    operation_ids_without_the_word_for_their_method: {
        "discover_launchpad": _ACTIVITY,
        "discover_lifx": _ACTIVITY,
        "discover_mqtt": _ACTIVITY,
        "discover_music_assistant": _ACTIVITY,
        "discover_sendspin_servers": _ACTIVITY,
        "discover_wleds": _ACTIVITY,
        "export_config": "A GET, as a browser downloads it by its address",
        "pair_hub_again": _ACTIVITY,
        "play_next_scene": "The path is /next, as on every player",
        "play_next_song": "The path is /next, as on every player",
        "play_previous_scene": "The path is /previous, as on every player",
        "play_previous_song": "The path is /previous, as on every player",
        "press_pad": _PAD,
        "release_pad": _PAD,
        "shut_down": "A verb of two words",
        "start_pairing": _ACTIVITY,
        "write_log": "A line for LedFx's log. Nobody can read it back as a thing",
    },
    answers_with_another_status_than_their_method_has: {
        "create_notification 204": "LedFx passes it on and keeps nothing",
        "duplicate_virtual 201": "It makes a virtual",
    },
    puts_of_which_everything_is_optional: {},
    things_with_both_usage_and_removal: {},
    resources_that_no_path_is_called_after: {
        "audio_device": "It is below /audio",
    },
}


@pytest.mark.parametrize("rule", EXCEPTIONS, ids=lambda rule: rule.__name__)
def test_v2_keeps_the_rule(rule: Rule) -> None:
    assert set(rule(_v2())) == set(EXCEPTIONS[rule])


def test_every_singleton_is_one() -> None:
    segments = {s for path in _v2().paths() for s in path.split("/")}
    assert segments >= SINGLETONS


def _operation_of(status: str) -> dict[str, object]:
    return {"operationId": "get_it", "responses": {status: {}}}


def _id(name: str) -> dict[str, object]:
    return {"name": name, "in": "path", "schema": {}}


def _route(method: str, path: str, **operation: object) -> dict[str, object]:
    return {path: {method: {**_operation_of("200"), **operation}}}


@pytest.mark.parametrize(
    ("rule", "paths"),
    [
        (
            parameters_that_are_not_snake_case,
            _route(
                "get",
                "/a",
                parameters=[{"name": "maxSize", "in": "query", "schema": {}}],
            ),
        ),
        (
            paths_of_more_than_two_collections,
            _route("get", "/as/{a_id}/bs/{b_id}/cs/{c_id}"),
        ),
        (
            paths_of_more_than_two_collections,
            _route("get", "/as/{a_id}/bs/{b_id}/cs"),
        ),
        (
            fixed_words_that_can_be_an_id,
            _route("get", "/as/{a_id}/bs", parameters=[_id("a_id")])
            | _route("get", "/as/new/{b_id}", parameters=[_id("b_id")]),
        ),
        *(
            (
                answers_with_another_status_than_their_method_has,
                _route("get", "/as") | _route(method, path, responses={status: {}}),
            )
            for method, path, status in [
                ("put", "/a", "204"),
                ("patch", "/a", "204"),
                ("delete", "/a", "200"),
                ("post", "/as/{a_id}/go", "201"),
            ]
        ),
        (
            answers_with_another_status_than_their_method_has,
            {"/as": {"get": _operation_of("200"), "post": _operation_of("200")}},
        ),
        (
            paths_one_letter_apart,
            _route("get", "/as/{a_id}/effect") | _route("get", "/as/{a_id}/effects"),
        ),
        (paths_one_letter_apart, _route("get", "/pads") | _route("get", "/pans")),
        (
            puts_of_which_everything_is_optional,
            _route(
                "put",
                "/a",
                requestBody={
                    "content": {"application/json": {"schema": {"type": "object"}}}
                },
            ),
        ),
        (
            things_with_both_usage_and_removal,
            _route("get", "/as/{a_id}/usage") | _route("get", "/as/{a_id}/removal"),
        ),
    ],
)
def test_a_rule_tells(rule: Rule, paths: dict[str, object]) -> None:
    """Also one that nothing in v2 breaks, or not in this way."""
    assert list(rule(_api({"paths": paths})))
