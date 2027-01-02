import asyncio
import errno
import logging
import os
import socket
import ssl
import sys
from pathlib import Path

from aiohttp import web, web_app

from ledfx.api import RestApi
from ledfx.api.origin_policy import origin_middleware
from ledfx.api.v2 import mount_v2
from ledfx.https import ServedCertificate, UnusableCertificate
from ledfx.loop_thread import log_failure_of
from ledfx.notifications import show_in_tray
from ledfx.web_page import add_web_page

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


def page_url(scheme: str, host: str, port: int) -> str:
    """Where this computer opens the page of a LedFx that listens on host."""
    shown = "localhost" if host == "0.0.0.0" else host_in_url(host)
    return f"{scheme}://{shown}:{port}"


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
    def __init__(self, ledfx, host, port, port_s):
        """Initialize the HTTP server"""

        self.app = web.Application(
            client_max_size=5 * 1024 * 1024,  # 5 MB
            middlewares=[origin_middleware(ledfx, listens_on=host)],
        )
        self.api = RestApi(ledfx)

        self.register_routes()

        self._ledfx = ledfx
        self.host = host
        self.port = port
        self.port_s = port_s
        # With port 0 the system picks one, and start_tcpsite() puts it in here.
        self.base_url = page_url("http", host, port)
        # Set by start(); None until then, so a stop before it has nothing
        # to clean up (#2260).
        self.runner: web.AppRunner | None = None
        # A stop can come while start() still waits.
        self._stopped = False
        self._following_certificate: asyncio.Task[None] | None = None

    def register_routes(self):
        self.api.register_routes(self.app)
        add_web_page(self.app)

    def build_api_v2(self) -> None:
        """Add API v2. Call it once before start(), and after the plugin registries
        load, which is after this server is built (core.py)."""
        mount_v2(self.app, self._ledfx)

    async def start(self, ssl_certs: tuple[str, str] | None = None) -> bool:
        """Returns whether LedFx has its port. Without it, LedFx stops."""
        # Nothing can be added to the app from here on.
        runner = web.AppRunner(self.app)
        self.runner = runner
        await runner.setup()

        try:
            await self.start_tcpsite(runner)
        except OSError as error:
            await self.handle_start_error(error)
            return False
        if ssl_certs and not self._stopped:
            await self._start_https(runner, *ssl_certs)
        return True

    async def _start_https(self, runner: web.AppRunner, chain: str, key: str) -> None:
        """Listen for HTTPS too. LedFx goes on without it if that fails: it is
        reached over http, and the lights don't need either.

        Reads the files on the loop: a wait for a thread would let a stop come in
        the middle of the start."""
        try:
            certificate = ServedCertificate(chain, key)
        except UnusableCertificate as error:
            _LOGGER.error("HTTPS is off: %s.", error)
            return
        try:
            await self.start_tcpsite(runner, certificate.listener_context)
        except (OSError, OverflowError) as error:  # OverflowError: no such port
            _LOGGER.error(
                "HTTPS is off: port %d can't be used (%s). Another one can be chosen "
                "with --port_secure.",
                self.port_s,
                error,
            )
            return
        certificate.warn_of_trouble()
        if not self._stopped:
            self._following_certificate = asyncio.create_task(
                certificate.follow_files()
            )
            log_failure_of(self._following_certificate)

    async def start_tcpsite(
        self, runner: web.AppRunner, ssl_context: ssl.SSLContext | None = None
    ) -> None:
        port = self.port_s if ssl_context else self.port
        site = web.TCPSite(runner, self.host, port, ssl_context=ssl_context)
        await site.start()
        if not ssl_context and self.port == 0:
            self.port = port = runner.addresses[0][1]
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
        url = page_url("https" if ssl_context else "http", self.host, port)
        if not ssl_context:
            # Never the https one: LedFx doesn't know the name that its
            # certificate is for, and a browser refuses any other.
            self.base_url = url
        _LOGGER.info("Started webinterface at %s", url)

    def _why_it_cannot_listen(self, error: OSError) -> str:
        """The reason and what helps, for people."""
        if error.errno == errno.EADDRINUSE:
            return (
                f"Something is running on port {self.port}. Is LedFx already running? "
                "If not, start LedFx with another port, such as --port 9000."
            )
        if isinstance(error, PermissionError):
            return (
                f"This computer doesn't let LedFx use port {self.port}. Start LedFx "
                "with another one, such as --port 9000."
            )
        # asyncio's own error for an address that isn't here has no number.
        if isinstance(error, socket.gaierror) or error.errno in (
            errno.EADDRNOTAVAIL,
            None,
        ):
            return (
                f"LedFx can't listen on {self.host}. Start it with --host 0.0.0.0, "
                'then change "Listen on" in the settings.'
            )
        return f"LedFx can't listen on port {self.port}: {error}"

    async def handle_start_error(self, error: OSError) -> None:
        _LOGGER.warning(
            "Shutting down - Failed to create HTTP server at port %d: %s.",
            self.port,
            error,
        )
        reason = self._why_it_cannot_listen(error)
        _LOGGER.warning("%s", reason)
        show_in_tray(self._ledfx, f"LedFx couldn't start. {reason}")
        await asyncio.sleep(2)  # the notification shows until LedFx stops
        self._ledfx.stop(1)

    async def stop(self):
        self._stopped = True
        if self._following_certificate is not None:
            self._following_certificate.cancel()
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
