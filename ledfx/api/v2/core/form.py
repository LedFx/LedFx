"""Request bodies that are a form with a file: multipart/form-data."""

from dataclasses import dataclass

from aiohttp import BodyPartReader, web
from aiohttp.http_exceptions import HttpProcessingError
from pydantic import BaseModel

from ledfx.api.v2.core.problem import (
    ProblemDetailError,
    ProblemError,
    validation_problem,
)

FORM_MEDIA_TYPE = "multipart/form-data"


@dataclass(frozen=True)
class UploadFile:
    """Marks the field of a body model that takes a file:
    Annotated[bytes, UploadFile(max_bytes=...)]. Its route then takes a form in
    place of JSON, with a part for each field."""

    max_bytes: int


def largest_part(body: object) -> int | None:
    """How large a part of the form can be; None when the body is JSON."""
    if not (isinstance(body, type) and issubclass(body, BaseModel)):
        return None
    return max(
        (
            marker.max_bytes
            for field in body.model_fields.values()
            for marker in field.metadata
            if isinstance(marker, UploadFile)
        ),
        default=None,
    )


async def read_form(
    request: web.Request, fields: frozenset[str], max_part_bytes: int
) -> dict[str, bytes]:
    """The parts of the form by their names. It reads no more than one part of
    max_part_bytes for each field: a part that is too large, has another name or
    comes twice ends it."""
    parts: dict[str, bytes] = {}
    try:
        reader = await request.clone(client_max_size=max_part_bytes).multipart()
        while (part := await reader.next()) is not None:
            if not isinstance(part, BodyPartReader):
                raise ValueError("a form in a form")  # noqa: TRY004 - the client's
            name = part.name or ""
            if name not in fields:
                raise _refused_part(name, "Extra inputs are not permitted")
            if name in parts:
                raise _refused_part(name, "Send this once")
            # aiohttp refuses a part over client_max_size.
            parts[name] = bytes(await part.read(decode=False))
    except web.HTTPRequestEntityTooLarge:
        raise ProblemError(
            413,
            "too-large",
            "Request too large",
            f"A part of the form is larger than {max_part_bytes // 1024**2} MB",
        ) from None
    except (ValueError, RuntimeError, AssertionError, HttpProcessingError):
        # What aiohttp's reader raises for a form that is broken off or has no
        # boundary
        raise ProblemError(
            400,
            "malformed",
            "Malformed request",
            f"The request body is not valid {FORM_MEDIA_TYPE}",
        ) from None
    return parts


def _refused_part(name: str, msg: str) -> ProblemError:
    return validation_problem(
        [ProblemDetailError(loc=["body", name], msg=msg, type="extra_forbidden")]
    )
