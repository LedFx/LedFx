"""What LedFx knows about a newer release, and when it looks."""

import asyncio
import threading
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
import requests

from ledfx import updates
from ledfx.events import Event, Events, Resource, ResourceChangedEvent
from ledfx.loop_thread import on_loop_thread
from ledfx.updates import (
    INSTALLED_OTHERWISE,
    NOT_WHILE_OFFLINE,
    ONLY_A_RELEASE,
    Release,
    UpdateCheck,
    Updates,
    check_for_update,
    why_not_to_install,
)
from tests.test_utilities.fake_ledfx import fake_ledfx


def release(version: str) -> Release:
    return Release(
        version, datetime(2026, 12, 1, tzinfo=UTC), "https://example.com", ""
    )


class GitHub:
    """Names the latest release, or doesn't answer."""

    def __init__(self) -> None:
        self.latest: Release | None = release("99.0.0")
        self.asked = 0

    def __call__(self) -> Release:
        self.asked += 1
        if self.latest is None:
            raise requests.ConnectionError("no network")
        return self.latest


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> GitHub:
    monkeypatch.setenv("IS_RELEASE", "true")
    monkeypatch.setattr(updates, "FRESH_SECONDS", 0)
    github = GitHub()
    monkeypatch.setattr(updates, "_latest_release", github)
    return github


@pytest.fixture
async def ledfx() -> MagicMock:
    ledfx = fake_ledfx()
    ledfx.loop = asyncio.get_running_loop()
    ledfx.events = Events(ledfx)
    ledfx.updates = Updates(ledfx)
    return ledfx


# --- which release is newer -------------------------------------------------------


@pytest.mark.parametrize(
    ("running", "latest", "status"),
    [
        ("3.0.0", "3.0.1", "available"),
        ("3.9.0", "3.10.0", "available"),
        ("3.0.0", "3.0.0", "up_to_date"),
        # We called 3.1.0 back: GitHub's latest is the one before it again.
        ("3.1.0", "3.0.0", "up_to_date"),
        ("3.0.0rc1", "2.2.1", "up_to_date"),
        ("3.0.0rc1", "3.0.0rc2", "available"),
        ("3.0.0rc2", "3.0.0", "available"),
        ("3.0.0", "3.0.0rc2", "up_to_date"),
    ],
)
def test_only_a_higher_version_is_an_update(
    github: GitHub,
    monkeypatch: pytest.MonkeyPatch,
    running: str,
    latest: str,
    status: str,
) -> None:
    monkeypatch.setattr(updates, "PROJECT_VERSION", running)
    github.latest = release(latest)
    check = check_for_update(offline=False, turned_on=True)
    assert check == (status, github.latest)


# --- GitHub's answer --------------------------------------------------------------

ANSWER = {
    "tag_name": "v3.1.0",
    "published_at": "2026-12-01T00:00:00Z",
    "html_url": "https://example.com",
    "body": None,
}


def with_answer(monkeypatch: pytest.MonkeyPatch, answer: object) -> None:
    monkeypatch.setenv("IS_RELEASE", "true")
    response = MagicMock(**{"json.return_value": answer})
    monkeypatch.setattr(requests, "get", MagicMock(return_value=response))


@pytest.mark.parametrize(
    "answer",
    [{}, [], None, {**ANSWER, "tag_name": "nightly"}, {**ANSWER, "published_at": ""}],
)
def test_an_answer_that_names_no_release_is_none(
    monkeypatch: pytest.MonkeyPatch, answer: object
) -> None:
    """As from a hotel's network, which answers in the place of others."""
    with_answer(monkeypatch, answer)
    check = check_for_update(offline=False, turned_on=True)
    assert check == ("check_failed", None)


@pytest.mark.parametrize(
    ("body", "notes"),
    [
        (None, ""),
        (
            """## [3.1.0](https://example.com/a...b) (2026-12-01)\r


### Bug Fixes

* **audio:** hear `ALSA` ([#12](https://example.com/12)) by @somebody
  * also on a Pi
""",
            """3.1.0 (2026-12-01)

Bug Fixes

- audio: hear ALSA (#12) by @somebody
  - also on a Pi""",
        ),
        ("<!-- for us -->\n1 * 2 is **not** [a link]", "1 * 2 is not [a link]"),
        ("![the page](https://example.com/a.png) <b>bold</b>", "the page <b>bold</b>"),
    ],
)
def test_the_notes_are_plain_text(
    monkeypatch: pytest.MonkeyPatch, body: str | None, notes: str
) -> None:
    with_answer(monkeypatch, {**ANSWER, "body": body})
    latest = check_for_update(offline=False, turned_on=True).latest
    assert latest is not None
    assert latest.notes == notes


@pytest.mark.parametrize(
    ("body", "notes"),
    [
        ("a" * 4000, "a" * 4000),
        ("a" * 3000 + "\n" + "b" * 999, "a" * 3000 + "\n" + "b" * 999),
        ("a" * 3000 + "\n\n" + "b" * 1000, "a" * 3000),
        ("a" * 4000 + "\nb", "a" * 4000),
        ("a" * 5000, "a" * 4000),
    ],
)
def test_long_notes_end_with_a_whole_line(
    monkeypatch: pytest.MonkeyPatch, body: str, notes: str
) -> None:
    with_answer(monkeypatch, {**ANSWER, "body": body})
    latest = check_for_update(offline=False, turned_on=True).latest
    assert latest is not None
    assert latest.notes == notes


# --- what LedFx knows -------------------------------------------------------------


async def test_a_look_that_fails_leaves_what_ledfx_knew(
    ledfx: MagicMock, github: GitHub
) -> None:
    ledfx.updates.look()
    known = ledfx.updates.known()
    github.latest = None

    assert ledfx.updates.look().status == "check_failed"

    assert ledfx.updates.known() == known._replace(last_check_failed=True)


async def test_a_release_that_was_called_back_is_offered_no_longer(
    ledfx: MagicMock, github: GitHub
) -> None:
    ledfx.updates.look()
    github.latest = release(updates.PROJECT_VERSION)
    ledfx.updates.look()
    assert ledfx.updates.known().status == "up_to_date"


async def test_what_the_tray_found_with_the_setting_off_shows_once_it_is_on(
    ledfx: MagicMock, github: GitHub
) -> None:
    ledfx.config.check_for_updates = False
    assert ledfx.updates.look().status == "turned_off"
    assert github.asked == 0
    assert ledfx.updates.look(asked_by_user=True).status == "available"
    assert ledfx.updates.known() == ("turned_off", None, None, False)
    ledfx.config.check_for_updates = True
    assert ledfx.updates.known().status == "available"


async def test_github_is_not_asked_again_within_a_minute(
    ledfx: MagicMock, github: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It answers an address 60 times an hour."""
    monkeypatch.setattr(updates, "FRESH_SECONDS", 60)
    github.latest = None
    ledfx.updates.look()  # no answer, so the next one asks
    github.latest = release("99.0.0")
    first = ledfx.updates.look()
    assert first.status == "available"
    assert await ledfx.updates.look_for_client() == first
    assert github.asked == 2
    ledfx.offline_mode = True
    assert ledfx.updates.look().status == "offline"


async def test_clients_that_ask_at_the_same_time_share_one_look(
    ledfx: MagicMock, github: GitHub
) -> None:
    looks = [ledfx.updates.look_for_client() for _ in range(5)]
    assert {check.status for check in await asyncio.gather(*looks)} == {"available"}
    assert github.asked == 1


async def test_who_gives_up_later_leaves_the_answer_of_a_newer_look(
    ledfx: MagicMock, github: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two clients wait for a look that hangs. The first gives up, and a third
    starts a new look, which has its answer before the second gives up."""
    answers = threading.Event()

    def hang() -> Release:
        answers.wait(10)
        raise requests.ConnectionError("no network")

    monkeypatch.setattr(updates, "_latest_release", hang)
    try:
        monkeypatch.setattr(updates, "LONGEST_CHECK_SECONDS", 0.05)
        first = asyncio.create_task(ledfx.updates.look_for_client())
        await asyncio.sleep(0)  # its time runs
        monkeypatch.setattr(updates, "LONGEST_CHECK_SECONDS", 0.5)
        second = asyncio.create_task(ledfx.updates.look_for_client())
        assert (await first).status == "check_failed"

        monkeypatch.setattr(updates, "_latest_release", github)
        assert (await ledfx.updates.look_for_client()).status == "available"
        assert not second.done()
        assert (await second).status == "check_failed"
        assert ledfx.updates.known().last_check_failed is False
    finally:
        answers.set()


async def notices(ledfx: MagicMock, act: Callable[[], object]) -> int:
    """How many notices about the update act gives."""
    heard: list[Event] = []

    def hear(event: ResourceChangedEvent) -> None:
        if event.resource == Resource.UPDATE:
            heard.append(event)

    stop = ledfx.events.add_listener(hear, Event.RESOURCE_CHANGED)
    await asyncio.to_thread(act)  # LedFx looks on a thread
    await asyncio.sleep(0)
    stop()
    return len(heard)


async def test_a_new_answer_is_told_and_the_same_one_is_not(
    ledfx: MagicMock, github: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    look = ledfx.updates.look
    assert await notices(ledfx, look) == 1
    github.latest = None
    assert await notices(ledfx, look) == 1  # the last look failed
    assert await notices(ledfx, look) == 0
    ledfx.config.check_for_updates = False
    assert await notices(ledfx, ledfx.updates.setting_changed) == 1
    assert await notices(ledfx, look) == 0


# --- once a day -------------------------------------------------------------------


@asynccontextmanager
async def daily_looks(ledfx: MagicMock) -> AsyncGenerator[asyncio.Queue[str]]:
    """LedFx looks by itself. What came of each look."""
    looks: asyncio.Queue[str] = asyncio.Queue()
    loop = asyncio.get_running_loop()

    def look() -> None:
        assert not on_loop_thread(loop)
        loop.call_soon_threadsafe(looks.put_nowait, ledfx.updates.look().status)

    looking = asyncio.create_task(ledfx.updates.look_every_day(look))
    try:
        yield looks
    finally:
        looking.cancel()


async def next_of(looks: asyncio.Queue[str]) -> str:
    async with asyncio.timeout(5):
        return await looks.get()


async def none_comes(looks: asyncio.Queue[str]) -> bool:
    await asyncio.sleep(0.05)
    return looks.empty()


async def test_ledfx_looks_at_the_start_and_then_waits(
    ledfx: MagicMock, github: GitHub
) -> None:
    async with daily_looks(ledfx) as looks:
        assert await next_of(looks) == "available"
        assert await none_comes(looks)


async def test_ledfx_looks_again_after_a_day(
    ledfx: MagicMock, github: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(updates, "DAY_SECONDS", 0.01)
    async with daily_looks(ledfx) as looks:
        for _ in range(3):
            assert await next_of(looks) == "available"


async def test_after_a_look_that_failed_ledfx_doesnt_wait_for_a_day(
    ledfx: MagicMock, github: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LedFx often starts before the network is there."""
    monkeypatch.setattr(updates, "RETRY_SECONDS", 0.01)
    github.latest = None
    async with daily_looks(ledfx) as looks:
        assert await next_of(looks) == "check_failed"
        github.latest = release("99.0.0")
        while await next_of(looks) != "available":
            pass
        assert await none_comes(looks)


async def test_a_look_that_breaks_is_not_the_last_one(
    ledfx: MagicMock, github: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As when the tray can't show what came of it."""
    monkeypatch.setattr(updates, "DAY_SECONDS", 0.01)
    look = MagicMock(side_effect=[OSError("no tray"), ledfx.updates.known()])
    monkeypatch.setattr(ledfx.updates, "look", look)
    async with daily_looks(ledfx) as looks:
        assert await next_of(looks) == "not_checked"


async def test_ledfx_looks_when_somebody_turns_it_on(
    ledfx: MagicMock, github: GitHub
) -> None:
    ledfx.config.check_for_updates = False
    ledfx.updates.setting_changed()
    async with daily_looks(ledfx) as looks:
        assert await next_of(looks) == "turned_off"
        assert github.asked == 0

        ledfx.config.check_for_updates = True
        ledfx.updates.setting_changed()
        assert await next_of(looks) == "available"

        ledfx.updates.setting_changed()  # it was on already
        assert await none_comes(looks)


async def test_turning_it_on_counts_also_when_another_look_ends_meanwhile(
    ledfx: MagicMock, github: GitHub
) -> None:
    ledfx.config.check_for_updates = False
    ledfx.updates.setting_changed()
    async with daily_looks(ledfx) as looks:
        assert await next_of(looks) == "turned_off"
        ledfx.config.check_for_updates = True
        ledfx.updates._remember(UpdateCheck("turned_off", None))
        ledfx.updates.setting_changed()
        assert await next_of(looks) == "available"


def test_ledfx_that_started_together_look_at_different_times(github: GitHub) -> None:
    known = Updates(fake_ledfx())
    waits = {known._seconds_to_the_next_look() for _ in range(100)}
    assert len(waits) > 90
    assert 0.9 * updates.DAY_SECONDS <= min(waits)
    assert max(waits) <= updates.DAY_SECONDS
    assert max(waits) - min(waits) > 60 * 60


# --- whether LedFx can install it -------------------------------------------------


def test_only_some_installations_update_themselves(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(updates, "UPDATE_THEMSELVES", {"windows_setup"})
    monkeypatch.setenv("IS_RELEASE", "true")
    assert why_not_to_install("windows_setup", offline=False) is None
    assert why_not_to_install("docker", offline=False) is INSTALLED_OTHERWISE
    assert why_not_to_install("windows_setup", offline=True) is NOT_WHILE_OFFLINE
    monkeypatch.setenv("IS_RELEASE", "false")
    assert why_not_to_install("windows_setup", offline=False) is ONLY_A_RELEASE
