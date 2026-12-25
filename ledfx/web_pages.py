"""LedFx's two web pages: the one from ui/ at /, and the one before it at /classic/.

The classic page has what the new one doesn't have yet. Its scripts, styles and fonts
name each other from the root, so those folders stay there. The new page has its files
directly in /static, where they are in nobody's way.
"""

import asyncio
import os

import aiohttp
from aiohttp import web
from aiohttp.typedefs import Handler

import ledfx_frontend

CLASSIC_PAGE = ledfx_frontend.where()
CLASSIC_FOLDERS = (
    "static/js",
    "static/css",
    "static/media",
    "modules",
    "fonts",
    "favicon",  # the new page has the same icons
)
# What each page has beside its index.html.
FILES = (
    "frontend_config.json",
    "manifest.json",
    "serviceWorker.js",
    "service-worker.js",
)
# LedFx 2 didn't say how long a browser may keep its page, so some show it for days after an
# update, from what they kept. When it then asks for a script that is gone, it gets this
# instead of staying blank. A reload asks LedFx for the page. Should the old one come even then,
# as from a server in between that keeps it, this doesn't reload for ever.
LEAVE_OLD_PAGE = (
    "const [visit] = performance.getEntriesByType('navigation');"
    "if (visit?.type !== 'reload') location.reload();"
)
# A browser may keep a page or a worker, but asks each time whether there is a newer one.
ASK_AGAIN = {"Cache-Control": "no-cache"}

NOT_BUILT = (
    "<!doctype html><title>LedFx</title>"
    "<p>LedFx runs, but its web page is not built: run <code>npm ci</code> and "
    "<code>npm run build</code> in the <code>ui</code> folder and restart LedFx, or use "
    '<a href="classic/">the classic page</a>.</p>'
)
# The classic page takes the address it is at for LedFx's, unless one is stored.
ADDED_TO_CLASSIC = (
    "<script>localStorage.getItem('ledfx-host')||localStorage.setItem('ledfx-host',"
    "new URL('..',location.href).href.replace(/\\/$/,''))</script>"
    '<a href="../" style="position:fixed;z-index:2000;bottom:4px;left:4px;'
    'font:12px sans-serif;color:#aaa">New page</a>'
)
# After a login the classic page goes to what it takes for its own integrations, at /.
# With this in the tab, the new page sends people on to /classic/ (ui/src/lib/classic.ts).
AFTER_LOGIN = "<script>sessionStorage.setItem('ledfx-classic-login','1')</script>"


def add_web_pages(app: web.Application) -> None:
    _add_classic_page(app.router)

    page = new_page_folder()
    if not os.path.isfile(os.path.join(page, "index.html")):
        app.router.add_get("/", _not_built)
        return
    app.router.add_static("/static", os.path.join(page, "static"))
    app.router.add_get("/", _file(page, "index.html"))
    for name in FILES:
        app.router.add_get(f"/{name}", _file(page, name))


def new_page_folder() -> str:
    """Where "npm run build" in ui/ puts the page, unless LEDFX_WEB_PAGE names a folder."""
    return os.getenv("LEDFX_WEB_PAGE") or os.path.join(os.path.dirname(__file__), "web")


def _add_classic_page(router: web.UrlDispatcher) -> None:
    # Before /static/js, which has these addresses too.
    router.add_get("/static/js/{name}.js", _script(f"{CLASSIC_PAGE}/static/js"))
    for folder in CLASSIC_FOLDERS:
        router.add_static(f"/{folder}", os.path.join(CLASSIC_PAGE, folder))
    router.add_get("/fonts.css", _file(CLASSIC_PAGE, "fonts.css"))
    router.add_get("/classic", _to_classic)
    router.add_get("/classic/", _classic_page(ADDED_TO_CLASSIC))
    # Where Spotify sends people after a login that the classic page began.
    router.add_get("/callback/", _classic_page(ADDED_TO_CLASSIC + AFTER_LOGIN))
    for name in FILES:
        router.add_get(f"/classic/{name}", _file(CLASSIC_PAGE, name))


def _script(folder: str) -> Handler:
    """Answers with the classic page's scripts, and for others with LEAVE_OLD_PAGE."""
    scripts = {entry.name: entry.path for entry in os.scandir(folder)}

    async def answer(request: web.Request) -> web.StreamResponse:
        if script := scripts.get(f"{request.match_info['name']}.js"):
            return web.FileResponse(script)
        return web.Response(
            text=LEAVE_OLD_PAGE, content_type="text/javascript", headers=ASK_AGAIN
        )

    return answer


def _file(folder: str, name: str) -> Handler:
    async def answer(_request: web.Request) -> web.StreamResponse:
        return web.FileResponse(os.path.join(folder, name), headers=ASK_AGAIN)

    return answer


async def _not_built(_request: web.Request) -> web.Response:
    return web.Response(
        status=503, text=NOT_BUILT, content_type="text/html", headers=ASK_AGAIN
    )


async def _to_classic(_request: web.Request) -> web.Response:
    # Relative: LedFx may be in a folder of another server.
    raise web.HTTPMovedPermanently("classic/")


def _classic_page(added: str) -> Handler:
    async def answer(_request: web.Request) -> web.Response:
        page = await asyncio.to_thread(_read, os.path.join(CLASSIC_PAGE, "index.html"))
        return web.Response(
            text=page.replace("<body>", "<body>" + added, 1),
            content_type="text/html",
            headers=ASK_AGAIN,
        )

    return answer


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as page:
        return page.read()


async def check_web_pages(address: str) -> None:
    """Raise unless LedFx at this address serves both pages, and the licenses of the new one."""
    marks = {
        "/": '<div id="app">',
        "/static/licenses.txt": "MIT",
        "/classic/": '<div id="root">',
    }
    async with aiohttp.ClientSession() as session:
        for path, mark in marks.items():
            async with session.get(address.rstrip("/") + path) as response:
                if response.status != 200 or mark not in await response.text():
                    raise RuntimeError(
                        f"{path} is not what it should be (status {response.status})"
                    )
