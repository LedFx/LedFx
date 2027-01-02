"""LedFx serves its web page at /, and leads there from where the one before it was."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import ledfx
from ledfx.core import LedFxCore
from ledfx.web_page import add_web_page, check_web_page, page_folder
from tests.test_schemas_at_start import core

__all__ = ["core"]  # a fixture

Client = TestClient[web.Request, web.Application]

NEW_FILES = {
    "index.html": '<!doctype html><div id="app"></div>',
    "static/index-1.js": "new script",
    "static/licenses.json": '[{"license": "MIT"}]',
    "manifest.json": '{"name": "new"}',
    "serviceWorker.js": "new worker",
    "service-worker.js": "new worker",
}
WORKERS = ("serviceWorker.js", "service-worker.js")


@pytest.fixture
def web_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Where LedFx looks for the page: a folder that is still empty."""
    folder = tmp_path / "web"
    folder.mkdir()
    monkeypatch.setenv("LEDFX_WEB_PAGE", str(folder))
    return folder


@pytest.fixture
def built(web_folder: Path) -> None:
    (web_folder / "static").mkdir()
    for name, text in NEW_FILES.items():
        (web_folder / name).write_text(text, encoding="utf-8")


@pytest.fixture
async def unbuilt_client(web_folder: Path) -> AsyncIterator[Client]:
    async with TestClient(TestServer(pages())) as client:
        yield client


@pytest.fixture
async def client(built: None) -> AsyncIterator[Client]:
    async with TestClient(TestServer(pages())) as client:
        yield client


def pages() -> web.Application:
    app = web.Application()
    add_web_page(app)
    return app


async def read_after_redirect(client: Client, path: str) -> str:
    async with client.get(path) as response:
        assert response.status == 200, path
        assert response.url.path == "/"
        return await response.text()


async def read(client: Client, path: str) -> str:
    async with client.get(path, allow_redirects=False) as response:
        assert response.status == 200, path
        return await response.text()


def test_the_page_is_in_the_folder_of_ledfx(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("LEDFX_WEB_PAGE", raising=False)
    monkeypatch.setattr(ledfx, "__file__", str(tmp_path / "__init__.py"))
    assert page_folder() == str(tmp_path / "web")


@pytest.mark.parametrize("name", NEW_FILES)
async def test_the_page_is_at_the_root(client: Client, name: str) -> None:
    path = "/" if name == "index.html" else f"/{name}"
    assert await read(client, path) == NEW_FILES[name]


@pytest.mark.parametrize("worker", WORKERS)
async def test_the_worker_of_the_page_at_classic_makes_way(
    client: Client, worker: str
) -> None:
    """Builds before 3.0.0 had the page of LedFx 2 there, with a worker of its own."""
    assert await read(client, f"/classic/{worker}") == NEW_FILES[worker]


async def test_a_browser_that_kept_the_page_of_ledfx_2_reloads(client: Client) -> None:
    """It asks for a script that LedFx has no more, and would stay blank without one."""
    async with client.get("/static/js/main.95c8873b.js") as response:
        assert response.status == 200
        assert response.content_type == "text/javascript"
        assert response.headers["Cache-Control"] == "no-cache"
        assert "location.reload()" in await response.text()


@pytest.mark.parametrize(
    ("address", "way"),
    [("/classic", "./"), ("/classic/", "../"), ("/callback/?code=1", "../")],
)
async def test_where_the_old_page_was_leads_to_the_page(
    client: Client, address: str, way: str
) -> None:
    async with client.get(address, allow_redirects=False) as response:
        assert response.status == 302
        # Relative, for a LedFx in a folder of another server.
        assert response.headers["Location"] == way
        assert response.headers["Cache-Control"] == "no-cache"
    assert await read_after_redirect(client, address) == NEW_FILES["index.html"]


@pytest.mark.parametrize(
    "path",
    ["/"]
    + [f"{folder}{worker}" for folder in ("/", "/classic/") for worker in WORKERS],
)
async def test_browsers_ask_for_a_newer_page_each_time(
    client: Client, path: str
) -> None:
    async with client.get(path) as response:
        assert response.headers["Cache-Control"] == "no-cache"


async def test_without_a_built_page_it_says_how_to_get_one(
    unbuilt_client: Client,
) -> None:
    async with unbuilt_client.get("/") as response:
        assert response.status == 503
        assert response.content_type == "text/html"
        assert response.headers["Cache-Control"] == "no-cache"
        page = await response.text()
    assert "npm run build" in page


async def test_the_smoke_test_wants_the_page(client: Client) -> None:
    await check_web_page(str(client.make_url("")))


async def test_the_smoke_test_fails_without_a_built_page(
    unbuilt_client: Client,
) -> None:
    with pytest.raises(RuntimeError, match="503"):
        await check_web_page(str(unbuilt_client.make_url("")))


async def test_the_smoke_test_fails_without_the_licenses(
    client: Client, web_folder: Path
) -> None:
    (web_folder / "static" / "licenses.json").unlink()
    with pytest.raises(RuntimeError, match="404") as refused:
        await check_web_page(str(client.make_url("")))
    assert "/static/licenses.json" in str(refused.value)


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
