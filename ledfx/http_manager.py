import asyncio
import logging
import os
import ssl
import sys
from pathlib import Path

from aiohttp import web, web_app

from ledfx.api import RestApi
from ledfx.api.origin_policy import TrustedProxy, origin_middleware
from ledfx.api.v2 import mount_v2
from ledfx.web_pages import add_web_pages

try:
    base_path = sys._MEIPASS
except BaseException:  # noqa: BLE001
    base_path = os.path.abspath(".")

_LOGGER = logging.getLogger(__name__)


def host_in_url(host: str) -> str:
    """host as a URL has it that this computer can open: an IPv6 address in its
    brackets, and this computer itself for one that means all its addresses."""
    host = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(host, host)
    if ":" not in host:
        return host
    return f"[{host.replace('%', '%25')}]"  # % starts the scope of an address


def forget_finished_apps() -> None:
    """Empty aiohttp's cache of handlers wrapped in their middlewares.

    It is one for the whole process and holds the applications of its last 1024
    entries, and through LedFx's the whole core. aiohttp has no public way to
    let go of one. An application that still runs fills it again.

    The cache is private: an aiohttp without it has nothing to empty."""
    cache = getattr(web_app, "_cached_build_middleware", None)
    clear = getattr(cache, "cache_clear", None)
    if clear is not None:
        clear()


class HttpServer:
    def __init__(self, ledfx, host, port, port_s, proxy: TrustedProxy | None = None):
        """Initialize the HTTP server"""

        self.app = web.Application(
            client_max_size=5 * 1024 * 1024,  # 5 MB
            middlewares=[origin_middleware(ledfx, listens_on=host, proxy=proxy)],
        )
        self.api = RestApi(ledfx)

        self.register_routes()

        self._ledfx = ledfx
        self.host = host
        self.port = port
        self.port_s = port_s
        self.proxy = proxy
        # Set by start(); None until then, so a stop before it has nothing
        # to clean up (#2260).
        self.runner: web.AppRunner | None = None

    def register_routes(self):
        self.api.register_routes(self.app)
        add_web_pages(self.app)

    async def start(self, ssl_certs=None):
        # v2 binds its routes here, not in __init__: the plugin registries
        # load after this server is built (core.py), and the app freezes in
        # AppRunner.setup().
        mount_v2(self.app, self._ledfx)
        runner = web.AppRunner(self.app)
        self.runner = runner
        await runner.setup()

        try:
            await self.start_tcpsite(runner)
            if ssl_certs:
                ssl_context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
                ssl_context.load_cert_chain(*ssl_certs)
                await self.start_tcpsite(runner, ssl_context)
        except OSError as error:
            await self.handle_start_error(error, self.port)
            return
        if self.proxy is not None:
            try:
                await self.start_proxy_site(runner, self.proxy)
            except OSError as error:
                await self.handle_start_error(error, self.proxy.port)

    async def start_tcpsite(
        self, runner: web.AppRunner, ssl_context: ssl.SSLContext | None = None
    ) -> None:
        port = self.port_s if ssl_context else self.port
        site = web.TCPSite(runner, self.host, port, ssl_context=ssl_context)
        await site.start()
        # Report the bound listener after both config and CLI overrides.
        if not ssl_context and (address_file := os.getenv("LEDFX_HTTP_ADDRESS_FILE")):
            address = runner.addresses[0]
            host, port = address[:2]
            if len(address) == 4 and address[3] and "%" not in host:
                host = f"{host}%{address[3]}"
            try:
                await asyncio.to_thread(
                    Path(address_file).write_text,
                    f"{host_in_url(host)}:{port}",
                    encoding="ascii",
                )
            except OSError as exc:
                _LOGGER.warning("Cannot publish HTTP health check address: %s", exc)
        scheme = "https" if ssl_context else "http"
        shown = "localhost" if self.host == "0.0.0.0" else host_in_url(self.host)
        self.base_url = f"{scheme}://{shown}:{port}"
        _LOGGER.info("Started webinterface at %s", self.base_url)

    async def start_proxy_site(
        self, runner: web.AppRunner, proxy: TrustedProxy
    ) -> None:
        # IPv4 and IPv6 can have the same port open twice, and it tells the proxy.
        if proxy.port in {address[1] for address in runner.addresses}:
            raise OSError("LedFx's usual port has to be another one")
        every_address = "::" if ":" in proxy.address else "0.0.0.0"
        await web.TCPSite(runner, every_address, proxy.port).start()
        _LOGGER.info("Port %s is for the proxy at %s", proxy.port, proxy.address)

    async def handle_start_error(self, error: OSError, port: int) -> None:
        _LOGGER.error(
            "Shutting down - Failed to create HTTP server at port %d: %s.",
            port,
            error,
        )
        _LOGGER.error("Is LedFx Already Running? If not, try a different port.")
        if self._ledfx.icon is not None and self._ledfx.icon.HAS_NOTIFICATION:
            self._ledfx.icon.notify(
                f"Failed to start: something is running on port {port}\nIs LedFx already running?"
            )
        await asyncio.sleep(2)  # the notification shows until LedFx stops
        self._ledfx.stop(1)

    async def stop(self):
        if self.runner is None:
            # Never started: aiohttp refuses to shut down an app that was
            # never set up, and there is nothing to clean up (#2260).
            return
        try:
            await self.app.shutdown()
            await self.runner.cleanup()
            await self.app.cleanup()
        finally:
            # Or each in-place restart keeps the LedFx before it.
            forget_finished_apps()
