"""LedFx's web page, which is made in ui/, at /. Addresses of the page before it lead there."""

import os

import aiohttp
from aiohttp import web
from aiohttp.typedefs import Handler

import ledfx

WORKERS = ("serviceWorker.js", "service-worker.js")
# What the page has beside its index.html and /static.
FILES = ("manifest.json", *WORKERS)
# Where the page of LedFx 2 was in builds before 3.0.0, and where Spotify sent people after a
# login on it, each with the way to the page. The ways are relative, as LedFx may be in a folder
# of another server. A browser keeps what is after the "#", so a bookmark of a part of that page
# leads to the same part of this one (ui/src/lib/router.svelte.ts).
OLD_ADDRESSES = {"/classic": "./", "/classic/": "../", "/callback/": "../"}
# LedFx 2 didn't say how long a browser may keep its page, so some show it for days after an
# update, from what they kept. When it then asks for a script that is gone, it gets this
# instead of staying blank. A reload asks LedFx for the page. Should the old one come even then,
# as from a server in between that keeps it, this doesn't reload for ever.
OLD_SCRIPTS = "/static/js/{name}.js"
LEAVE_OLD_PAGE = (
    "const [visit] = performance.getEntriesByType('navigation');"
    "if (visit?.type !== 'reload') location.reload();"
)
# A browser may keep a page or a worker, but asks each time whether there is a newer one.
ASK_AGAIN = {"Cache-Control": "no-cache"}

NOT_BUILT = (
    "<!doctype html><title>LedFx</title>"
    "<p>LedFx runs, but its web page is not built: run <code>npm ci</code> and "
    "<code>npm run build</code> in the <code>ui</code> folder and restart LedFx.</p>"
)


def add_web_page(app: web.Application) -> None:
    router = app.router
    router.add_get(OLD_SCRIPTS, _leave_old_page)  # before /static, which has it too
    for address, way in OLD_ADDRESSES.items():
        router.add_get(address, _to_the_page(way))

    page = page_folder()
    if not os.path.isfile(os.path.join(page, "index.html")):
        router.add_get("/", _not_built)
        return
    router.add_static("/static", os.path.join(page, "static"))
    router.add_get("/", _file(page, "index.html"))
    for name in FILES:
        router.add_get(f"/{name}", _file(page, name))
    # The page at /classic/ had a worker of its own, which makes way like the one at /.
    for name in WORKERS:
        router.add_get(f"/classic/{name}", _file(page, name))


def page_folder() -> str:
    """Where "npm run build" in ui/ puts the page, unless LEDFX_WEB_PAGE names a folder."""
    return os.getenv("LEDFX_WEB_PAGE") or os.path.join(
        os.path.dirname(ledfx.__file__), "web"
    )


def _file(folder: str, name: str) -> Handler:
    async def answer(_request: web.Request) -> web.StreamResponse:
        return web.FileResponse(os.path.join(folder, name), headers=ASK_AGAIN)

    return answer


def _to_the_page(way: str) -> Handler:
    async def answer(_request: web.Request) -> web.Response:
        raise web.HTTPFound(way, headers=ASK_AGAIN)

    return answer


async def _leave_old_page(_request: web.Request) -> web.Response:
    return web.Response(
        text=LEAVE_OLD_PAGE, content_type="text/javascript", headers=ASK_AGAIN
    )


async def _not_built(_request: web.Request) -> web.Response:
    return web.Response(
        status=503, text=NOT_BUILT, content_type="text/html", headers=ASK_AGAIN
    )


async def check_web_page(address: str) -> None:
    """Raise unless LedFx at this address serves its page, with the licenses."""
    marks = {"/": '<div id="app">', "/static/licenses.json": '"MIT"'}
    async with aiohttp.ClientSession() as session:
        for path, mark in marks.items():
            async with session.get(address.rstrip("/") + path) as response:
                if response.status != 200 or mark not in await response.text():
                    raise RuntimeError(
                        f"{path} is not what it should be (status {response.status})"
                    )
