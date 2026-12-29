"""GET /licenses: the work of others in LedFx."""

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient

from ledfx.api.v2.routes import licenses as routes
from ledfx.licenses import License

Client = TestClient[web.Request, web.Application]

SOME = {
    "aiohttp": License(
        id="aiohttp",
        name="aiohttp",
        version="3.14.5",
        license="Apache-2.0",
        url="https://pypi.org/project/aiohttp/3.14.5/",
        text="Take it.",
    ),
    "portaudio": License(
        id="portaudio",
        name="PortAudio",
        version=None,
        license=None,
        url="https://example.com/",
        text=None,
    ),
}


@pytest.fixture(autouse=True)
def some_licenses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(routes, "licenses", lambda: SOME)


async def test_the_list_has_no_texts(v2_client: Client) -> None:
    resp = await v2_client.get("/api/v2/licenses")

    assert resp.status == 200
    assert await resp.json() == [
        {
            "id": "aiohttp",
            "name": "aiohttp",
            "version": "3.14.5",
            "license": "Apache-2.0",
            "url": "https://pypi.org/project/aiohttp/3.14.5/",
            "has_text": True,
        },
        {
            "id": "portaudio",
            "name": "PortAudio",
            "version": None,
            "license": None,
            "url": "https://example.com/",
            "has_text": False,
        },
    ]


@pytest.mark.parametrize(
    ("license_id", "text"), [("aiohttp", "Take it."), ("portaudio", None)]
)
async def test_one_comes_with_its_text(
    v2_client: Client, license_id: str, text: str | None
) -> None:
    resp = await v2_client.get(f"/api/v2/licenses/{license_id}")

    assert resp.status == 200
    answer = await resp.json()
    assert (answer["id"], answer["text"]) == (license_id, text)
    assert answer["has_text"] is (text is not None)


@pytest.mark.parametrize("license_id", ["ledfx", "..%2F..%2FLICENSE.txt"])
async def test_what_is_not_in_the_list_is_a_404(
    v2_client: Client, license_id: str
) -> None:
    resp = await v2_client.get(f"/api/v2/licenses/{license_id}")

    assert resp.status == 404
    assert (await resp.json())["type"] == "urn:ledfx:problem:not-found"
