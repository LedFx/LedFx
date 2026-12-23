"""Request bodies that are a form with a file: multipart/form-data."""

from dataclasses import dataclass
from typing import cast

from aiohttp import BodyPartReader, web
from aiohttp.http_exceptions import HttpProcessingError
from pydantic import BaseModel

from ledfx.api.v2.core.problem import (
    ProblemDetailError,
    ProblemError,
    refused_at,
    validation_problem,
)
from ledfx.messages import Message, Sentence

FORM_MEDIA_TYPE = "multipart/form-data"


_FILE_TOO_LARGE = Sentence("file_too_large", "This file is larger than {most_mb} MB.")
_SENT_TWICE = Message("form_part_sent_twice", "Send this once")


@dataclass(frozen=True)
class UploadFile:
    """Marks the field of a body model that takes a file:
    Annotated[bytes, UploadFile(max_bytes=...)]. Its route then takes a form in
    place of JSON, with a part for each field."""

    max_bytes: int
    too_large: Sentence = _FILE_TOO_LARGE  # with most_mb


def largest_file(body: object) -> UploadFile | None:
    """The largest file that the form takes; None when the body is JSON."""
    if not (isinstance(body, type) and issubclass(body, BaseModel)):
        return None
    files = [
        marker
        for field in body.model_fields.values()
        for marker in field.metadata
        if isinstance(marker, UploadFile)
    ]
    return max(files, key=lambda file: file.max_bytes) if files else None


async def read_form(
    request: web.Request, fields: frozenset[str], largest: UploadFile
) -> dict[str, bytes]:
    """The parts of the form by their names. It reads no more than one part of
    the largest file's size for each field: a part that is too large, has another
    name or comes twice ends it."""
    parts: dict[str, bytes] = {}
    try:
        reader = await request.clone(client_max_size=largest.max_bytes).multipart()
        while (part := await reader.next()) is not None:
            if not isinstance(part, BodyPartReader):
                raise ValueError("a form in a form")  # noqa: TRY004 - the client's
            name = part.name or ""
            if name not in fields:
                raise validation_problem(
                    [
                        ProblemDetailError(
                            loc=["body", name],
                            msg="Extra inputs are not permitted",
                            type="extra_forbidden",
                        )
                    ]
                )
            if name in parts:
                raise refused_at(["body", name], _SENT_TWICE)
            # aiohttp refuses a part over client_max_size. It says that it returns
            # bytes, but it is the bytearray it read into.
            parts[name] = bytes(cast(bytearray, await part.read(decode=False)))
    except web.HTTPRequestEntityTooLarge:
        raise ProblemError(
            413,
            "too-large",
            largest.too_large(most_mb=largest.max_bytes // 1024**2),
        ) from None
    except (ValueError, RuntimeError, AssertionError, HttpProcessingError):
        # What aiohttp's reader raises for a form that is broken off or has no
        # boundary
        raise ProblemError(
            400,
            "malformed",
            Message(
                "body_not_a_form",
                "The request body is not valid {media_type}",
                media_type=FORM_MEDIA_TYPE,
            ),
        ) from None
    return parts
