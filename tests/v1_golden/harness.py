"""Record raw v1 responses and compare them with committed goldens.

A scenario is a list of requests replayed through a real aiohttp server that
serves the family's v1 endpoints over a fake core. Each response is kept as
its status and exact body text. Set LEDFX_UPDATE_GOLDENS=1 to rewrite the
golden files instead of comparing, and review the diff before committing.
"""

import io
import itertools
import json
import os
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import MagicMock

from aiohttp import FormData, web
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image, ImageSequence, UnidentifiedImageError

from ledfx.api import RestEndpoint
from ledfx.ids import ids_from
from tests.test_utilities.listed_ids import ListedIdSource

GOLDEN_ROOT = Path(__file__).parent
# Object reprs in some v1 reasons carry a memory address.
_ADDRESS = re.compile(r" at 0x[0-9a-fA-F]+")
# pydantic error texts link to docs for the installed version.
_PYDANTIC_DOCS = re.compile(r"https://errors\.pydantic\.dev/[0-9.]+/")


@dataclass(frozen=True)
class Raw:
    """A request body sent as-is (e.g. invalid JSON)."""

    text: str


@dataclass(frozen=True)
class Form:
    """A multipart upload. The golden names the file; its bytes stay here."""

    path: str | None
    file_name: str
    file: bytes | None

    def data(self) -> FormData:
        form = FormData(default_to_multipart=True)
        if self.path is not None:
            form.add_field("path", self.path)
        if self.file is not None:
            form.add_field("file", self.file, filename=self.file_name)
        return form

    def recorded(self) -> dict[str, str | None]:
        return {"path": self.path, "file": self.file_name}


# Mapping, not dict: dict is invariant, so a dict[str, str] literal would not fit.
Body = Raw | Form | Mapping[str, object] | Sequence[object] | None
Step = tuple[str, str, Body]


def updating() -> bool:
    return os.environ.get("LEDFX_UPDATE_GOLDENS") == "1"


def build_app(
    ledfx: MagicMock, endpoints: Sequence[type[RestEndpoint]]
) -> web.Application:
    app = web.Application()
    for endpoint in endpoints:
        path: str = endpoint.ENDPOINT_PATH
        app.router.add_route("*", path, endpoint(ledfx).handler)
    return app


def picture(data: bytes) -> str:
    """What a picture shows of itself. Its bytes change with Pillow's version."""
    try:
        image = Image.open(io.BytesIO(data))
    except UnidentifiedImageError:
        return f"no picture, bytes: {len(data)}"
    with image:
        frames = getattr(image, "n_frames", 1)
        shown = f"{image.format} {image.width}x{image.height}, frames: {frames}"
        if frames == 1:
            return shown
        loops = f"loop: {image.info.get('loop')}"
        durations = [_duration(frame) for frame in ImageSequence.Iterator(image)]
        if len(set(durations)) == 1:
            return f"{shown} of {durations[0]}, {loops}"
        return f"{shown} of {', '.join(durations)}, {loops}"


def _duration(frame: Image.Image) -> str:
    frame.load()  # a WebP frame has its duration only now
    return f"{frame.info.get('duration')} ms"


def as_sent(text: str) -> str:
    return text


async def replay(
    app: web.Application,
    steps: Sequence[Step],
    scrub: Callable[[str], str] = as_sent,
) -> list[object]:
    """Send each step and record its answer. The ids that LedFx makes end in
    0000000001, 0000000002, ... scrub replaces what else differs from run to
    run in a family's answers, such as times."""
    with ids_from(ListedIdSource(itertools.count(1))):
        return await _replay(app, steps, scrub)


async def _replay(
    app: web.Application, steps: Sequence[Step], scrub: Callable[[str], str]
) -> list[object]:
    records: list[object] = []
    async with TestClient(TestServer(app)) as client:
        for method, path, body in steps:
            if isinstance(body, Raw):
                response = await client.request(
                    method,
                    path,
                    data=body.text,
                    headers={"Content-Type": "application/json"},
                )
                sent: object = {"raw": body.text}
            elif isinstance(body, Form):
                response = await client.request(method, path, data=body.data())
                sent = {"form": body.recorded()}
            elif body is None:
                response = await client.request(method, path)
                sent = None
            else:
                response = await client.request(method, path, json=body)
                sent = body
            record: dict[str, object] = {
                "request": [method, path, sent],
                "status": response.status,
            }
            if response.content_type.startswith(("image/", "application/octet")):
                record["content_type"] = response.content_type
                record["picture"] = picture(await response.read())
            else:
                text = _ADDRESS.sub(" at 0x0", await response.text())
                text = _PYDANTIC_DOCS.sub("https://errors.pydantic.dev/X/", text)
                record["body"] = scrub(text)
            records.append(record)
    return records


def check(family: str, name: str, records: list[object]) -> None:
    """Compare records with tests/v1_golden/<family>/<name>.json (or write it)."""
    path = GOLDEN_ROOT / family / f"{name}.json"
    if updating():
        path.parent.mkdir(exist_ok=True)
        text = json.dumps(records, indent=2, ensure_ascii=False)
        path.write_text(text + "\n", encoding="utf-8")
        return
    assert path.exists(), f"no golden {path}; record it with LEDFX_UPDATE_GOLDENS=1"
    expected = json.loads(path.read_text(encoding="utf-8"))
    assert records == expected


def golden_names(family: str) -> set[str]:
    return {path.stem for path in (GOLDEN_ROOT / family).glob("*.json")}
