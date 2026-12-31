"""The update in the menu of the tray, where LedFx can install one itself."""

import logging
import sys
import threading
from typing import TYPE_CHECKING

from ledfx.api.v2.core.jobs import JOBS_KEY
from ledfx.api.v2.install_job import start_install
from ledfx.consts import PROJECT_VERSION
from ledfx.errors import LedFxError
from ledfx.events import Event, Resource, ResourceChangedEvent
from ledfx.loop_thread import start_on_loop
from ledfx.notifications import notify

if TYPE_CHECKING:
    import pystray

    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

# Of MessageBoxW: Yes and No, a question mark, and in front of other windows.
_QUESTION = 0x4 | 0x20 | 0x10000
_YES = 6


class TrayUpdate:
    """Shows "Update to 3.1.0 now…" while LedFx can install that version, asks before it
    does, and tells what came of it."""

    def __init__(self, ledfx: "LedFxCore", icon: "pystray.Icon") -> None:
        self._ledfx = ledfx
        self._icon = icon
        self._shown: str | None = None
        self._asking = threading.Lock()

    def menu_item(self) -> "pystray.MenuItem":
        import pystray

        def text(_: pystray.MenuItem) -> str:
            return f"Update to {self._version()} now…"

        def is_shown(_: pystray.MenuItem) -> bool:
            return self._version() is not None

        return pystray.MenuItem(text, self.ask, visible=is_shown)

    def follow(self) -> None:
        """Keep the menu as it should be from now on."""
        self._ledfx.events.add_listener(self._refresh, Event.RESOURCE_CHANGED)

    def tell_of_last_install(self) -> None:
        """Say what came of an update, at the first start after it."""
        last = self._ledfx.updates.last_install
        if last is None or not last.is_news:
            return
        now = f"LedFx is now version {last.install.to_version}."
        notify(self._ledfx, "Update", last.failure or now)

    def ask(self) -> None:
        """Ask whether to update now. The tray goes on meanwhile."""
        threading.Thread(
            target=self._ask_once, name="Update question", daemon=True
        ).start()

    def _ask_once(self) -> None:
        version = self._version()
        if version is None or not self._asking.acquire(blocking=False):
            return
        try:
            yes = _is_confirmed(
                f"Update LedFx {PROJECT_VERSION} to {version} now?\n\n"
                "LedFx downloads it, checks it and restarts. Your lights go dark for "
                "about ten seconds."
            )
        finally:
            self._asking.release()
        if yes:
            start_on_loop(self._ledfx.loop, self._install(version))

    async def _install(self, version: str) -> None:
        jobs = self._ledfx.http.app[JOBS_KEY]
        try:
            job = await start_install(self._ledfx, jobs, confirmed=version)
        except LedFxError as error:
            notify(self._ledfx, "Update", error.told)
            return
        notify(self._ledfx, "Update", f"LedFx is downloading {version}.")
        await jobs.wait_for_end(job.id)
        if job.problem is not None:
            notify(self._ledfx, "Update", job.problem.detail)

    def _version(self) -> str | None:
        package = self._ledfx.updates.known().package
        return None if package is None else package.version

    def _refresh(self, event: ResourceChangedEvent) -> None:
        if event.resource != Resource.UPDATE:
            return
        version = self._version()
        if version != self._shown:
            self._shown = version
            self._icon.update_menu()


def _is_confirmed(question: str) -> bool:
    """Whether somebody answers yes in a window of Windows. Blocks until then."""
    if sys.platform == "win32":
        import ctypes

        answer = ctypes.windll.user32.MessageBoxW(None, question, "LedFx", _QUESTION)
        return answer == _YES
    return False
