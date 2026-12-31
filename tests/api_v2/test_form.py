"""A body with a file is a form: multipart/form-data."""

from typing import Annotated

import pytest
from aiohttp import FormData, MultipartWriter
from pydantic import BaseModel, ConfigDict, Field

from ledfx.api.v2.core.binding import BuildError, bind
from ledfx.api.v2.core.form import UploadFile
from ledfx.api.v2.core.openapi import build_openapi
from ledfx.api.v2.core.router import Router
from ledfx.configuration.jsonshape import as_dict
from tests.api_v2.conftest import Client, ServeRoutes

MAX_BYTES = 6 * 1024 * 1024  # more than the server takes in other bodies


class Upload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, Field(min_length=1, max_length=20)]
    file: Annotated[bytes, UploadFile(max_bytes=MAX_BYTES)]
    replace: bool = False


class Stored(BaseModel):
    name: str
    size: int
    replace: bool


router = Router(tag="t")


@router.post("/uploads", status=201)
async def upload_thing(body: Upload) -> Stored:
    return Stored(name=body.name, size=len(body.file), replace=body.replace)


@pytest.fixture
async def client(serve_routes: ServeRoutes) -> Client:
    return await serve_routes(router)


def form(**fields: str | bytes) -> FormData:
    data = FormData(default_to_multipart=True)
    for name, value in fields.items():
        file_name = "a.png" if isinstance(value, bytes) else None
        data.add_field(name, value, filename=file_name)
    return data


async def test_the_parts_of_a_form_become_the_body(client: Client) -> None:
    response = await client.post(
        "/uploads", data=form(name="Küche", file=b"\x00\xff\r\n", replace="true")
    )
    assert response.status == 201, await response.text()
    assert await response.json() == {"name": "Küche", "size": 4, "replace": True}


async def test_a_file_may_be_larger_than_other_bodies(client: Client) -> None:
    response = await client.post("/uploads", data=form(name="a", file=bytes(MAX_BYTES)))
    assert response.status == 201
    assert (await response.json())["size"] == MAX_BYTES


async def test_a_part_over_its_limit_is_413(client: Client) -> None:
    response = await client.post(
        "/uploads", data=form(name="a", file=bytes(MAX_BYTES + 1))
    )
    assert response.status == 413
    problem = await response.json()
    assert problem["type"] == "urn:ledfx:problem:too-large"
    assert problem["message"] == {"key": "file_too_large", "params": {"most_mb": 6}}


@pytest.mark.parametrize(
    ("fields", "loc", "type_"),
    [
        ({"name": "a"}, ["body", "file"], "missing"),
        ({"file": b"1"}, ["body", "name"], "missing"),
        ({"name": "", "file": b"1"}, ["body", "name"], "string_too_short"),
        (
            {"name": "a", "file": b"1", "replace": "maybe"},
            ["body", "replace"],
            "bool_parsing",
        ),
        (
            {"name": "a", "file": b"1", "other": "x"},
            ["body", "other"],
            "extra_forbidden",
        ),
    ],
)
async def test_each_wrong_part_is_named(
    client: Client, fields: dict[str, str | bytes], loc: list[str], type_: str
) -> None:
    response = await client.post("/uploads", data=form(**fields))
    assert response.status == 422
    errors = (await response.json())["errors"]
    assert [(error["loc"], error["type"]) for error in errors] == [(loc, type_)]


async def test_a_part_sent_twice_is_refused(client: Client) -> None:
    data = form(name="a", file=b"1")
    data.add_field("name", "b")
    response = await client.post("/uploads", data=data)
    assert response.status == 422
    [error] = (await response.json())["errors"]
    assert (error["loc"], error["type"]) == (["body", "name"], "form_part_sent_twice")


async def test_an_unknown_part_ends_the_reading(client: Client) -> None:
    """Or a client could make LedFx keep any number of them."""
    response = await client.post(
        "/uploads",
        data=b'--x\r\nContent-Disposition: form-data; name="other"\r\n\r\nbroken off',
        headers={"Content-Type": "multipart/form-data; boundary=x"},
    )
    assert response.status == 422, await response.text()
    assert (await response.json())["errors"][0]["loc"] == ["body", "other"]


async def test_text_that_is_no_text_is_refused(client: Client) -> None:
    response = await client.post("/uploads", data=form(name=b"\xff", file=b"1"))
    assert response.status == 422
    assert (await response.json())["errors"][0]["type"] == "string_unicode"


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"no form",
        b'--x\r\nContent-Disposition: form-data; name="name"\r\n\r\nhalf',
        b"--x\r\nno header\r\n\r\n",
    ],
)
async def test_a_broken_form_is_400(client: Client, body: bytes) -> None:
    response = await client.post(
        "/uploads",
        data=body,
        headers={"Content-Type": "multipart/form-data; boundary=x"},
    )
    assert response.status == 400, await response.text()
    assert (await response.json())["type"] == "urn:ledfx:problem:malformed"


async def test_a_form_without_a_boundary_is_400(client: Client) -> None:
    response = await client.post(
        "/uploads", data=b"x", headers={"Content-Type": "multipart/form-data"}
    )
    assert response.status == 400


async def test_a_form_in_a_form_is_400(client: Client) -> None:
    with MultipartWriter("form-data") as outer:
        with MultipartWriter("mixed") as inner:
            inner.append("x")
        outer.append(inner)
    response = await client.post("/uploads", data=outer)
    assert response.status == 400


async def test_another_body_is_415(client: Client) -> None:
    for response in (
        await client.post("/uploads", json={"name": "a"}),
        await client.post("/uploads"),
    ):
        assert response.status == 415
        assert (await response.json())["message"] == {
            "key": "body_media_type_not_supported",
            "params": {"media_type": "multipart/form-data"},
        }


def test_a_form_cannot_be_left_out() -> None:
    optional = Router(tag="t")
    default = Upload(name="a", file=b"")

    @optional.post("/uploads")
    async def upload_or_not(body: Upload = default) -> Stored:
        return Stored(name=body.name, size=0, replace=False)

    with pytest.raises(BuildError):
        bind(optional.routes[0])


def test_the_spec_shows_a_form() -> None:
    spec = build_openapi([bind(router.routes[0])], version="2.0.0")
    operation = as_dict(as_dict(as_dict(spec["paths"])["/api/v2/uploads"])["post"])
    assert operation["requestBody"] == {
        "required": True,
        "content": {
            "multipart/form-data": {"schema": {"$ref": "#/components/schemas/Upload"}}
        },
    }
    assert {"400", "413", "415", "422"} <= as_dict(operation["responses"]).keys()
    schemas = as_dict(as_dict(spec["components"])["schemas"])
    properties = as_dict(as_dict(schemas["Upload"])["properties"])
    assert as_dict(properties["file"])["format"] == "binary"
