"""LedFx serves its web page at /, and the one before it at /classic/."""

import re
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from ledfx.core import LedFxCore
from ledfx.web_pages import add_web_pages, check_web_pages
from tests.test_schemas_at_start import core

__all__ = ["core"]  # a fixture

Client = TestClient[web.Request, web.Application]

NEW_FILES = {
    "index.html": '<!doctype html><div id="app"></div>',
    "static/index-1.js": "new script",
    "static/licenses.txt": "MIT License",
    "manifest.json": '{"name": "new"}',
    "frontend_config.json": '{"new": true}',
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
    add_web_pages(app)
    return app


async def read(client: Client, path: str) -> str:
    async with client.get(path, allow_redirects=False) as response:
        assert response.status == 200, path
        return await response.text()


@pytest.mark.parametrize("name", NEW_FILES)
async def test_the_new_page_is_at_the_root(client: Client, name: str) -> None:
    path = "/" if name == "index.html" else f"/{name}"
    assert await read(client, path) == NEW_FILES[name]


@pytest.mark.parametrize("folder", ["/classic/", "/callback/"])
async def test_the_classic_page_finds_ledfx_and_the_new_page(
    client: Client, folder: str
) -> None:
    """Spotify sends people back to /callback/, where only that page knows what to do."""
    page = await read(client, folder)
    assert '<div id="root">' in page
    assert '<a href="../"' in page
    assert page.index("ledfx-host") < page.index('<div id="root">')


async def test_only_a_login_leaves_its_mark_in_the_tab(client: Client) -> None:
    """The new page sends whoever has it on to the classic page (ui/src/lib/classic.ts)."""
    assert "sessionStorage.setItem('ledfx-classic-login'" in await read(
        client, "/callback/"
    )
    assert "ledfx-classic-login" not in await read(client, "/classic/")


async def test_what_the_classic_page_loads_is_there(client: Client) -> None:
    page = await read(client, "/classic/")
    addresses = set(re.findall(r'(?:src|href)="(/[^"]+)"', page))
    assert any(address.startswith("/static/js/") for address in addresses)
    assert any(address.startswith("/static/css/") for address in addresses)
    for address in addresses:
        async with client.get(address) as response:
            assert response.status == 200, address
    fonts = re.findall(r"url\('\.(/fonts/[^']+)'\)", await read(client, "/fonts.css"))
    assert fonts
    styles = [address for address in addresses if address.startswith("/static/css/")]
    media = [
        address
        for style in styles
        for address in re.findall(r"/static/media/[\w.-]+", await read(client, style))
    ]
    assert media
    for address in [*fonts, *media, "/modules/yz-audio-visualiser.js"]:
        async with client.get(address) as response:
            assert response.status == 200, address


@pytest.mark.parametrize("name", ["frontend_config.json", "manifest.json", *WORKERS])
async def test_the_classic_page_has_files_of_its_own(client: Client, name: str) -> None:
    assert await read(client, f"/classic/{name}") != NEW_FILES[name]


async def test_a_browser_that_kept_the_page_of_ledfx_2_reloads(client: Client) -> None:
    """It asks for a script that LedFx has no more, and would stay blank without one."""
    async with client.get("/static/js/main.95c8873b.js") as response:
        assert response.status == 200
        assert response.content_type == "text/javascript"
        assert response.headers["Cache-Control"] == "no-cache"
        assert "location.reload()" in await response.text()
    for address in re.findall(r'src="(/[^"]+)"', await read(client, "/classic/")):
        assert "location.reload()" not in (await read(client, address))[:200]


async def test_classic_without_a_slash_leads_to_it(client: Client) -> None:
    async with client.get("/classic", allow_redirects=False) as response:
        assert response.status == 301
        # Relative, for a LedFx in a folder of another server.
        assert response.headers["Location"] == "classic/"


@pytest.mark.parametrize(
    "path",
    ["/", "/classic/", "/callback/"]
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
    assert '<a href="classic/">' in page
    assert '<div id="root">' in await read(unbuilt_client, "/classic/")


async def test_the_smoke_test_wants_both_pages(client: Client) -> None:
    await check_web_pages(str(client.make_url("")))


async def test_the_smoke_test_fails_without_a_built_page(
    unbuilt_client: Client,
) -> None:
    with pytest.raises(RuntimeError, match=r"/ .*503"):
        await check_web_pages(str(unbuilt_client.make_url("")))


async def test_the_smoke_test_fails_without_the_licenses(
    client: Client, web_folder: Path
) -> None:
    (web_folder / "static" / "licenses.txt").unlink()
    with pytest.raises(RuntimeError, match=r"/static/licenses\.txt .*404"):
        await check_web_pages(str(client.make_url("")))


async def test_the_smoke_test_fails_without_the_classic_page(
    client: Client, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "index.html").write_text("something else", encoding="utf-8")
    monkeypatch.setattr("ledfx.web_pages.CLASSIC_PAGE", str(tmp_path))
    with pytest.raises(RuntimeError, match="/classic/ is not what it should be"):
        await check_web_pages(str(client.make_url("")))


def test_ledfx_asks_for_its_pages_in_the_smoke_test(
    core: LedFxCore, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def not_there(_address: str) -> None:
        raise RuntimeError("no page")

    monkeypatch.setattr("ledfx.core.check_web_pages", not_there)
    core.ci_testing = True

    with pytest.raises(RuntimeError, match="no page"):
        core.loop.run_until_complete(core.async_start())
    core.loop.run_until_complete(core.async_stop(4))
