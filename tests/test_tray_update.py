"""The tray offers an update while LedFx can install it, and asks before it does."""

import asyncio
import ctypes
import datetime
import json
import sys
import threading
from datetime import UTC
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import web

from ledfx import self_update, tray_update
from ledfx.api.v2.core.jobs import JOBS_KEY, add_jobs
from ledfx.consts import PROJECT_VERSION
from ledfx.core import LedFxCore
from ledfx.errors import Conflict, NotReady
from ledfx.events import Events, Resource, ResourceChangedEvent
from ledfx.log_queue import LogQueue
from ledfx.messages import Message
from ledfx.self_update import NOTE_FILE, LastInstall, StartedInstall
from ledfx.tray_update import TrayUpdate
from ledfx.update_list import SignedPackage, package_name
from ledfx.updates import KnownUpdate
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.waiting import until

if TYPE_CHECKING:
    import pystray

PACKAGE = SignedPackage("99.0.0", "99.0.0", package_name("99.0.0"), 1000, "0" * 64)


class Icon(MagicMock):
    HAS_NOTIFICATION = True


@pytest.fixture
async def ledfx(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    # pystray picks a desktop when it is imported, which fails without one.
    monkeypatch.setenv("PYSTRAY_BACKEND", "dummy")
    ledfx = fake_ledfx()
    ledfx.loop = asyncio.get_running_loop()
    ledfx.events = Events(ledfx)
    ledfx.icon = Icon()
    ledfx.http.app = web.Application()
    add_jobs(ledfx.http.app)
    offer(ledfx, PACKAGE)
    return ledfx


def offer(ledfx: MagicMock, package: SignedPackage | None) -> None:
    known = KnownUpdate("available", None, None, False, package)
    ledfx.updates.known = MagicMock(return_value=known)


@pytest.fixture
def tray(ledfx: MagicMock) -> TrayUpdate:
    return TrayUpdate(ledfx, ledfx.icon)


class Person:
    """Answers the question."""

    def __init__(self, answer: bool) -> None:
        self.answer = answer
        self.asked: list[str] = []
        self.has_answered = threading.Event()
        self.has_answered.set()

    def __call__(self, question: str) -> bool:
        self.asked.append(question)
        assert self.has_answered.wait(5)
        return self.answer


@pytest.fixture
def install(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    install = MagicMock(side_effect=Conflict(Message("a_key", "Not now.")))
    monkeypatch.setattr(tray_update, "start_install", install)
    return install


def notified(ledfx: MagicMock) -> list[str]:
    return [call.args[0] for call in ledfx.icon.notify.call_args_list]


async def until_notified(ledfx: MagicMock, *names: str) -> None:
    """Until it has said as many things as these, and each names its own."""
    await until(lambda: len(notified(ledfx)) == len(names))
    said = notified(ledfx)
    assert all(name in each for name, each in zip(names, said, strict=True))


def test_the_item_is_there_while_ledfx_can_install_it(
    ledfx: MagicMock, tray: TrayUpdate
) -> None:
    item: pystray.MenuItem = tray.menu_item()
    assert item.visible and "99.0.0" in item.text
    offer(ledfx, None)
    assert not item.visible


async def test_the_menu_is_made_again_when_the_version_changes(
    ledfx: MagicMock, tray: TrayUpdate
) -> None:
    tray.follow()

    async def tell(resource: Resource) -> int:
        ledfx.events.fire_event(ResourceChangedEvent(resource, None))
        await asyncio.sleep(0)
        return ledfx.icon.update_menu.call_count

    assert await tell(Resource.JOB) == 0
    assert await tell(Resource.UPDATE) == 1
    assert await tell(Resource.UPDATE) == 1
    offer(ledfx, None)
    assert await tell(Resource.UPDATE) == 2


async def choose(tray: TrayUpdate) -> None:
    """Choose the item, and answer the question."""
    tray.ask()
    await no_more_questions()


def questions() -> list[threading.Thread]:
    return [each for each in threading.enumerate() if each.name == "Update question"]


async def no_more_questions() -> None:
    for thread in questions():
        await asyncio.to_thread(thread.join, 5)


async def test_nothing_happens_without_a_yes(
    ledfx: MagicMock,
    tray: TrayUpdate,
    install: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    person = Person(answer=False)
    monkeypatch.setattr(tray_update, "_is_confirmed", person)
    await choose(tray)
    assert len(person.asked) == 1
    assert "99.0.0" in person.asked[0]
    await asyncio.sleep(0.05)
    install.assert_not_called()


async def test_one_question_is_enough(
    tray: TrayUpdate, install: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = Person(answer=False)
    person.has_answered.clear()
    monkeypatch.setattr(tray_update, "_is_confirmed", person)
    for _ in range(3):
        tray.ask()
    await until(lambda: person.asked and len(questions()) == 1)
    person.has_answered.set()
    await no_more_questions()
    assert len(person.asked) == 1
    await choose(tray)
    assert len(person.asked) == 2


async def test_after_a_yes_the_tray_starts_the_job_and_says_why_it_failed(
    ledfx: MagicMock,
    tray: TrayUpdate,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tray_update, "_is_confirmed", Person(answer=True))
    jobs = ledfx.http.app[JOBS_KEY]

    async def fail() -> None:
        raise NotReady(Message("update_download_broke_off", "It broke off."))

    async def start(core: object, its_jobs: object, confirmed: str) -> object:
        assert (core, its_jobs, confirmed) == (ledfx, jobs, "99.0.0")
        return jobs.start("install-update", fail())

    monkeypatch.setattr(tray_update, "start_install", start)
    await choose(tray)
    await until_notified(ledfx, "99.0.0", "It broke off.")


async def test_the_tray_says_why_an_update_cant_be_installed(
    ledfx: MagicMock,
    tray: TrayUpdate,
    install: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tray_update, "_is_confirmed", Person(answer=True))
    await choose(tray)
    await until_notified(ledfx, "Not now.")


@pytest.mark.parametrize(
    ("failure", "is_news", "names"),
    [
        (None, True, ["3.1.0"]),
        (Message("update_not_installed", "It stays."), True, ["It stays."]),
        (Message("update_not_installed", "It stays."), False, []),
    ],
)
async def test_the_first_start_after_an_update_says_what_came_of_it(
    ledfx: MagicMock,
    tray: TrayUpdate,
    failure: Message | None,
    is_news: bool,
    names: list[str],
) -> None:
    started = StartedInstall("3.0.0", "3.1.0", datetime.datetime.now(UTC))
    ledfx.updates.last_install = LastInstall(started, failure, is_news)
    tray.tell_of_last_install()
    said = notified(ledfx)
    assert len(said) == len(names)
    assert all(name in each for name, each in zip(names, said, strict=True))


async def test_without_an_update_the_tray_says_nothing(
    ledfx: MagicMock, tray: TrayUpdate
) -> None:
    tray.tell_of_last_install()
    assert not notified(ledfx)


@pytest.mark.parametrize(
    ("pressed", "is_yes"),
    # IDYES, IDNO, and 0 when Windows couldn't show the window.
    [(6, True), (7, False), (0, False)],
)
def test_only_a_yes_in_the_window_is_one(
    monkeypatch: pytest.MonkeyPatch, pressed: int, is_yes: bool
) -> None:
    show = MagicMock(return_value=pressed)
    user32 = SimpleNamespace(MessageBoxW=show)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    assert tray_update._is_confirmed("Now?") is is_yes
    _, question, _, kind = show.call_args.args
    assert question == "Now?"
    assert kind & 0xF == 4  # MB_YESNO


# --- in LedFx itself -------------------------------------------------------------------


def test_a_ledfx_that_starts_after_an_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It says what came of it, clears up, and offers the next one."""
    monkeypatch.setenv("PYSTRAY_BACKEND", "dummy")
    monkeypatch.setattr("ledfx.core.freeze_what_stays", MagicMock())
    monkeypatch.setattr(LogQueue, "install", MagicMock())
    monkeypatch.setattr(self_update, "installation_kind", lambda: "windows_setup")
    program = tmp_path / "LedFx" / "current"
    monkeypatch.setattr(sys, "executable", str(program / "LedFx.exe"))
    package = program.parent / "packages" / package_name(PROJECT_VERSION)

    async def take_requests(*_: object) -> None:
        # From now on an install can have its package there.
        assert not package.exists()

    http = MagicMock(start=AsyncMock(side_effect=take_requests), stop=AsyncMock())
    monkeypatch.setattr("ledfx.core.HttpServer", MagicMock(return_value=http))
    package.parent.mkdir(parents=True)
    package.touch()
    settings = tmp_path / "settings"
    settings.mkdir()
    note = {
        "from_version": "0.0.1",
        "to_version": PROJECT_VERSION,
        "started_at": "2026-12-27T01:02:03+00:00",
        "outcome": None,
    }
    (settings / NOTE_FILE).write_text(json.dumps(note), encoding="utf-8")

    icon = Icon()
    core = LedFxCore(str(settings), icon=icon, offline_mode=True)

    def offers_the_update() -> bool:
        return any("99.0.0" in item.text for item in icon.menu)

    async def run() -> None:
        await core.async_start()
        try:
            assert core.updates.last_install is not None
            assert any(
                PROJECT_VERSION in call.args[0] for call in icon.notify.call_args_list
            )
            http.start.assert_awaited_once()

            assert not offers_the_update()
            icon.update_menu.reset_mock()
            known = KnownUpdate("available", None, None, False, PACKAGE)
            monkeypatch.setattr(core.updates, "known", lambda: known)
            core.events.fire_event(ResourceChangedEvent(Resource.UPDATE, None))
            await until(lambda: icon.update_menu.called)
            assert offers_the_update()
        finally:
            await core.async_stop(4)

    try:
        core.loop.run_until_complete(run())
    finally:
        core.loop.close()
