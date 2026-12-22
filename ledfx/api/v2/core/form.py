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
    kind: str = "file"  # what people call it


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
            f"This {largest.kind} is larger than {largest.max_bytes // 1024**2} MB.",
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
