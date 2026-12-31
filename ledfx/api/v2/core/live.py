"""Live messages: typed handlers for the v2 websocket, declared per family and
found with pkgutil, as routes are. LiveMessages is the table of them: it checks
a message and calls its handler."""

import importlib
import inspect
import pkgutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TypeVar, get_args

from aiohttp import web
from pydantic import ValidationError

from ledfx.api.v2.core.binding import BuildError, Depends, dependency
from ledfx.api.v2.core.live_connection import Connection
from ledfx.api.v2.core.problem import (
    ProblemError,
    json_body,
    refused_at,
    validation_errors,
    validation_problem,
)
from ledfx.api.v2.models.live import BinaryMessage, ClientMessage, ServerMessage
from ledfx.configuration.fields import RUNTIME_CONTEXT
from ledfx.messages import Message

LIVE_PACKAGE = "ledfx.api.v2.live"
MAX_TEXT_BYTES = 64 * 1024

Handler = Callable[..., ServerMessage | None]
F = TypeVar("F", bound=Handler)


@dataclass(frozen=True)
class LiveSpec:
    handler: Handler
    tag: str
    # What LedFx sends later because of the message, besides the answer.
    sends: tuple[type[ServerMessage] | BinaryMessage, ...]
    # What the client sends into the stream that the message opens.
    takes: tuple[BinaryMessage, ...]


class LiveRouter:
    """The message handlers of one family.

    A handler takes the message (its model names the type), and if it wants
    them the Connection and what a route can depend on (LedFxDep). It returns
    the answer, or None for a message that is answered only when it is
    refused. It runs on the loop and must not block.
    """

    def __init__(self, tag: str) -> None:
        self.tag = tag
        self.handlers: list[LiveSpec] = []

    def on(
        self,
        *,
        sends: Sequence[type[ServerMessage] | BinaryMessage] = (),
        takes: Sequence[BinaryMessage] = (),
    ) -> Callable[[F], F]:
        def decorator(fn: F) -> F:
            self.handlers.append(LiveSpec(fn, self.tag, tuple(sends), tuple(takes)))
            return fn

        return decorator


@dataclass(frozen=True)
class BoundHandler:
    spec: LiveSpec
    message_type: str
    model: type[ClientMessage]
    answer: type[ServerMessage] | None
    message_param: str
    connection_param: str | None
    dep_params: Mapping[str, Depends]

    def __call__(
        self, message: ClientMessage, connection: Connection
    ) -> ServerMessage | None:
        kwargs: dict[str, object] = {self.message_param: message}
        if self.connection_param is not None:
            kwargs[self.connection_param] = connection
        for name, dep in self.dep_params.items():
            kwargs[name] = dep.fn(connection.request)
        return self.spec.handler(**kwargs)


def message_type(model: type[ClientMessage] | type[ServerMessage]) -> str:
    """The ``type`` that messages of model have."""
    field = model.model_fields.get("type")
    names = get_args(field.annotation) if field is not None else ()
    if len(names) != 1 or not isinstance(names[0], str):
        raise BuildError(f"{model.__name__} needs a type, a Literal")
    return names[0]


def bind_handler(spec: LiveSpec) -> BoundHandler:
    """Read a handler's signature once; raise BuildError for what can't be
    bound."""
    where = f"message handler {spec.handler.__name__}"
    if inspect.iscoroutinefunction(spec.handler):
        raise BuildError(f"{where}: must not be a coroutine")
    signature = inspect.signature(spec.handler)
    messages: dict[str, type[ClientMessage]] = {}
    connection_param: str | None = None
    deps: dict[str, Depends] = {}
    for name, param in signature.parameters.items():
        annotation = param.annotation
        if annotation is inspect.Parameter.empty or isinstance(annotation, str):
            raise BuildError(f"{where}: parameter {name!r} needs a type annotation")
        dep = dependency(annotation)
        if dep is not None:
            deps[name] = dep
        elif annotation is Connection:
            connection_param = name
        elif isinstance(annotation, type) and issubclass(annotation, ClientMessage):
            messages[name] = annotation
        else:
            raise BuildError(f"{where}: cannot bind {name!r}: {annotation!r}")
    if len(messages) != 1:
        problem = "no ClientMessage" if not messages else "two messages"
        raise BuildError(f"{where}: takes {problem}")
    [(message_param, model)] = messages.items()
    answer = signature.return_annotation
    if answer is not None and not (
        isinstance(answer, type) and issubclass(answer, ServerMessage)
    ):
        raise BuildError(f"{where}: must return a ServerMessage or None")
    return BoundHandler(
        spec=spec,
        message_type=message_type(model),
        model=model,
        answer=answer,
        message_param=message_param,
        connection_param=connection_param,
        dep_params=deps,
    )


_NOT_JSON = Message("message_not_json", "The message is not valid JSON")


class LiveMessages:
    """Every message a client can send, by its type."""

    def __init__(self, routers: Sequence[LiveRouter]) -> None:
        self.handlers = [bind_handler(s) for r in routers for s in r.handlers]
        self._by_type: dict[str, BoundHandler] = {}
        for handler in self.handlers:
            other = self._by_type.setdefault(handler.message_type, handler)
            if other is not handler:
                raise BuildError(
                    f"message type {handler.message_type!r} is handled by"
                    f" {other.spec.handler.__name__} and"
                    f" {handler.spec.handler.__name__}"
                )
        self._by_model = {handler.model: handler for handler in self.handlers}

    def parse(self, text: str) -> ClientMessage:
        """The message in text. Raises ProblemError when it is too large, not
        JSON, of a type LedFx doesn't know, or not valid."""
        raw = text.encode()
        if len(raw) > MAX_TEXT_BYTES:
            raise ProblemError(
                413,
                "too-large",
                Message(
                    "message_too_large",
                    "A JSON message can be at most {most_bytes} bytes",
                    most_bytes=MAX_TEXT_BYTES,
                ),
            )
        message = json_body(raw, _NOT_JSON)  # a 400
        try:
            return self._model_for(message).model_validate_json(
                raw, strict=True, context=RUNTIME_CONTEXT
            )
        except ValidationError as err:
            raise validation_problem(validation_errors(err)) from None

    def _model_for(self, message: object) -> type[ClientMessage]:
        if not isinstance(message, dict):
            raise refused_at(
                [], Message("message_not_an_object", "A message must be a JSON object")
            )
        message_type = message.get("type")
        if not isinstance(message_type, str) or message_type not in self._by_type:
            known = ", ".join(sorted(self._by_type))
            raise refused_at(
                ["type"],
                Message(
                    "message_type_unknown", "type must be one of: {types}", types=known
                ),
            )
        return self._by_type[message_type].model

    def handle(
        self, message: ClientMessage, connection: Connection
    ) -> ServerMessage | None:
        """Do what a message asks, and return the answer."""
        return self._by_model[type(message)](message, connection)


LIVE_KEY: web.AppKey[LiveMessages] = web.AppKey("v2_live_messages", LiveMessages)


def discover_live_routers(package: str = LIVE_PACKAGE) -> list[LiveRouter]:
    """The LiveRouter named ``live`` of each module of package, in name order."""
    root = importlib.import_module(package)
    names = sorted(m.name for m in pkgutil.iter_modules(root.__path__, package + "."))
    found = [getattr(importlib.import_module(name), "live", None) for name in names]
    return [router for router in found if isinstance(router, LiveRouter)]
