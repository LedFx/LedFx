"""LedFx serves its web page at /, also to a browser that still has the one of LedFx 2."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from ledfx.core import LedFxCore
from ledfx.web_page import add_web_page, check_web_page
from tests.test_schemas_at_start import core

__all__ = ["core"]  # a fixture

Client = TestClient[web.Request, web.Application]

FILES = {
    "index.html": '<!doctype html><div id="app"></div>',
    "static/index-1.js": "script",
    "static/licenses.txt": "MIT License",
    "favicon/favicon.ico": "icon",
    "manifest.json": '{"name": "LedFx"}',
    "serviceWorker.js": "worker",
    "service-worker.js": "worker",
}


@pytest.fixture
def web_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Where LedFx looks for the page: a folder that is still empty."""
    folder = tmp_path / "web"
    folder.mkdir()
    monkeypatch.setenv("LEDFX_WEB_PAGE", str(folder))
    return folder


@pytest.fixture
def built(web_folder: Path) -> None:
    for name, text in FILES.items():
        (web_folder / name).parent.mkdir(exist_ok=True)
        (web_folder / name).write_text(text, encoding="utf-8")


@pytest.fixture
async def unbuilt_client(web_folder: Path) -> AsyncIterator[Client]:
    async with TestClient(TestServer(app())) as client:
        yield client


@pytest.fixture
async def client(built: None) -> AsyncIterator[Client]:
    async with TestClient(TestServer(app())) as client:
        yield client


def app() -> web.Application:
    app = web.Application()
    add_web_page(app)
    return app


@pytest.mark.parametrize("name", FILES)
async def test_ledfx_serves_the_page(client: Client, name: str) -> None:
    path = "/" if name == "index.html" else f"/{name}"
    async with client.get(path) as response:
        assert response.status == 200
        assert await response.text() == FILES[name]


@pytest.mark.parametrize("path", ["/", "/serviceWorker.js", "/service-worker.js"])
async def test_browsers_ask_for_a_newer_page_each_time(
    client: Client, path: str
) -> None:
    async with client.get(path) as response:
        assert response.headers["Cache-Control"] == "no-cache"


async def test_a_browser_that_kept_the_page_of_ledfx_2_reloads(client: Client) -> None:
    """It asks for a script that LedFx has no more, and would stay blank without one."""
    async with client.get("/static/js/main.95c8873b.js") as response:
        assert response.status == 200
        assert response.content_type == "text/javascript"
        assert response.headers["Cache-Control"] == "no-cache"
        assert "location.reload()" in await response.text()


@pytest.mark.parametrize(
    "path",
    [
        "/classic",
        "/classic/",
        "/callback/",
        "/fonts.css",
        "/fonts/Stop.ttf",
        "/modules/yz-audio-visualiser.js",
        "/frontend_config.json",
    ],
)
async def test_the_addresses_of_the_page_before_are_gone(
    client: Client, path: str
) -> None:
    async with client.get(path) as response:
        assert response.status == 404


async def test_without_a_built_page_it_says_how_to_get_one(
    unbuilt_client: Client,
) -> None:
    async with unbuilt_client.get("/") as response:
        assert response.status == 503
        assert response.content_type == "text/html"
        assert response.headers["Cache-Control"] == "no-cache"
        assert "npm run build" in await response.text()


async def test_the_smoke_test_wants_the_page(client: Client) -> None:
    await check_web_page(str(client.make_url("")))


async def test_the_smoke_test_fails_without_a_built_page(
    unbuilt_client: Client,
) -> None:
    with pytest.raises(RuntimeError, match=r"/ .*503"):
        await check_web_page(str(unbuilt_client.make_url("")))


@pytest.mark.parametrize("name", ["static/licenses.txt", "favicon/favicon.ico"])
async def test_the_smoke_test_fails_without_the_licenses_or_the_icon(
    client: Client, web_folder: Path, name: str
) -> None:
    (web_folder / name).unlink()
    with pytest.raises(RuntimeError, match=f"/{name} .*404"):
        await check_web_page(str(client.make_url("")))


def test_ledfx_asks_for_its_page_in_the_smoke_test(
    core: LedFxCore, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def not_there(_address: str) -> None:
        raise RuntimeError("no page")

    monkeypatch.setattr("ledfx.core.check_web_page", not_there)
    core.ci_testing = True

    with pytest.raises(RuntimeError, match="no page"):
        core.loop.run_until_complete(core.async_start())
    core.loop.run_until_complete(core.async_stop(4))
