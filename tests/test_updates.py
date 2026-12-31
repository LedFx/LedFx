"""What LedFx knows about a newer release, and when it looks."""

import asyncio
import json
import sys
import threading
import time
from collections.abc import AsyncGenerator, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from http.client import IncompleteRead
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar
from unittest.mock import MagicMock

import pytest
from typing_extensions import override

from ledfx import signed_update, updates
from ledfx.errors import Conflict, NotReady
from ledfx.events import Event, Events, Resource, ResourceChangedEvent
from ledfx.installation import InstallationKind
from ledfx.loop_thread import on_loop_thread
from ledfx.messages import Message, Told
from ledfx.signed_update import NOT_ACCEPTED
from ledfx.update_list import (
    SignedPackage,
    UpdateSource,
    package_name,
    update_source,
)
from ledfx.updates import (
    BEING_CHECKED,
    INSTALLED_OTHERWISE,
    NONE_KNOWN,
    NOT_WHILE_OFFLINE,
    ONLY_A_RELEASE,
    SETTINGS_IN_THE_WAY,
    KnownUpdate,
    Release,
    UpdateCheck,
    Updates,
    check_for_update,
    why_not_to_install,
)
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.waiting import until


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
            raise OSError("no network")
        return self.latest


@pytest.fixture(autouse=True)
def running_3_0_0(monkeypatch: pytest.MonkeyPatch) -> None:
    """Whatever this LedFx is: it can be a candidate, or newer than what is offered here."""
    monkeypatch.setattr(updates, "PROJECT_VERSION", "3.0.0")


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> GitHub:
    monkeypatch.setenv("IS_RELEASE", "true")
    monkeypatch.setattr(updates, "FRESH_SECONDS", 0)
    github = GitHub()
    monkeypatch.setattr(updates, "_latest_release", github)
    # Only a candidate asks for more: see the tests of candidates.
    monkeypatch.setattr(updates, "_next_candidate", MagicMock(return_value=None))
    return github


@pytest.fixture
async def ledfx() -> MagicMock:
    """One that may look by itself."""
    ledfx = fake_ledfx({"check_for_updates": True})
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


# --- candidates -------------------------------------------------------------------


def listed(version: str, **changed: object) -> dict[str, object]:
    """A release as GitHub lists it, with our signed list."""
    return {
        "tag_name": f"v{version}",
        "published_at": "2026-12-01T00:00:00Z",
        "html_url": "https://example.com",
        "body": None,
        "draft": False,
        "assets": [{"name": f"LedFx-{version}-update.json"}],
    } | changed


def look(
    monkeypatch: pytest.MonkeyPatch, running: str, latest: str, releases: object
) -> tuple[tuple[str, str], list[str]]:
    """What a LedFx of the running version finds, and which addresses it asked."""
    source = update_source()
    answers = {source.latest: listed(latest), source.releases: releases}
    asked: list[str] = []

    def answer(address: str) -> bytes:
        asked.append(address)
        known = answers[address]
        if isinstance(known, Exception):
            raise known
        return json.dumps(known).encode()

    monkeypatch.setenv("IS_RELEASE", "true")
    monkeypatch.setattr(updates, "PROJECT_VERSION", running)
    monkeypatch.setattr(updates, "download_from_github", answer)
    check = check_for_update(offline=False, turned_on=True)
    assert check.latest is not None
    return (check.status, check.latest.version), asked


@pytest.mark.parametrize(
    ("running", "others", "offered"),
    [
        ("3.0.0rc1", ["3.0.0rc2"], "3.0.0rc2"),
        ("3.0.0rc1", ["3.0.0rc2", "3.0.0rc10", "3.0.0rc9"], "3.0.0rc10"),
        ("3.0.0rc2", ["3.1.0rc1", "3.0.0rc3", "3.0.1rc1"], "3.0.0rc3"),
    ],
)
def test_a_candidate_finds_the_newest_of_its_own_version(
    monkeypatch: pytest.MonkeyPatch, running: str, others: list[str], offered: str
) -> None:
    releases = [listed(version) for version in [*others, running, "2.2.1"]]
    found, _ = look(monkeypatch, running, "2.2.1", releases)
    assert found == ("available", offered)


def test_a_candidate_takes_the_final_version_once_it_is_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """And not a later candidate, whichever GitHub lists first."""
    releases = [listed(version) for version in ("3.1.0rc1", "3.0.0rc3", "3.0.0")]
    found, asked = look(monkeypatch, "3.0.0rc1", "3.0.0", releases)
    assert found == ("available", "3.0.0")
    assert asked == [update_source().latest]


@pytest.mark.parametrize("running", ["3.0.0", "3.0.1"])
def test_a_final_version_never_looks_for_candidates(
    monkeypatch: pytest.MonkeyPatch, running: str
) -> None:
    releases = [listed("3.1.0rc1"), listed(f"{running}rc9")]
    found, asked = look(monkeypatch, running, "3.0.0", releases)
    assert found == ("up_to_date", "3.0.0")
    assert asked == [update_source().latest]


@pytest.mark.parametrize(
    "releases",
    [
        pytest.param(OSError("no network"), id="no answer"),
        pytest.param(IncompleteRead(b""), id="cut off"),
        pytest.param({"message": "API rate limit exceeded"}, id="refused"),
        pytest.param([], id="empty"),
        pytest.param([None, 1, "v3.0.0rc2"], id="no releases"),
        pytest.param([listed("3.0.0rc2", draft=True)], id="a draft"),
        pytest.param(
            [listed("3.0.0rc2", draft=True, published_at=None)], id="GitHub's draft"
        ),
        pytest.param([listed("3.0.0rc2", assets=[])], id="without our signed list"),
        pytest.param(
            [listed("3.0.0rc2", assets=[{"name": "LedFx-3.0.0rc1-update.json"}])],
            id="with the list of another",
        ),
        pytest.param([listed("3.0.0rc2", tag_name="nightly")], id="no version"),
        pytest.param([listed("3.0.0rc2", tag_name="v3.0.0-rc.2")], id="another way"),
        pytest.param([listed("3.0.0rc2", tag_name="v3.0.0rc2/../x")], id="a path"),
        pytest.param([listed("3.0.0rc2", tag_name="v3.0.0rc999999")], id="too high"),
        pytest.param([listed("3.0.0b9"), listed("3.0.0rc1")], id="none newer"),
        pytest.param([listed("3.1.0rc1")], id="of another version"),
    ],
)
def test_a_list_without_a_candidate_leaves_githubs_latest(
    monkeypatch: pytest.MonkeyPatch, releases: object
) -> None:
    found, _ = look(monkeypatch, "3.0.0rc1", "2.2.1", releases)
    assert found == ("up_to_date", "2.2.1")


# --- GitHub's answer --------------------------------------------------------------

ANSWER = {
    "tag_name": "v3.1.0",
    "published_at": "2026-12-01T00:00:00Z",
    "html_url": "https://example.com",
    "body": None,
}


def with_answer(monkeypatch: pytest.MonkeyPatch, answer: object) -> None:
    monkeypatch.setenv("IS_RELEASE", "true")
    download = MagicMock(return_value=json.dumps(answer).encode())
    monkeypatch.setattr(updates, "download_from_github", download)


@pytest.mark.parametrize(
    "answer",
    [
        {},
        [],
        None,
        {**ANSWER, "tag_name": "nightly"},
        {**ANSWER, "tag_name": None},
        {**ANSWER, "published_at": ""},
        {**ANSWER, "html_url": 1},
    ],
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


@pytest.mark.parametrize(
    "markup", ["<!--", "[", "![", "**a", "`", "#", " ", "\n", "[a]("]
)
def test_notes_full_of_markup_take_no_time(
    monkeypatch: pytest.MonkeyPatch, markup: str
) -> None:
    """The lights stand still while a regular expression runs."""
    with_answer(monkeypatch, {**ANSWER, "body": markup * 120_000})
    started = time.monotonic()
    assert check_for_update(offline=False, turned_on=True).status == "available"
    assert time.monotonic() - started < 1


class _Answers(BaseHTTPRequestHandler):
    """Answers as GitHub does, or as something that means no good."""

    asked: ClassVar[int]

    def do_GET(self) -> None:
        _Answers.asked += 1
        if self.path == "/redirects":
            self.send_response(302)
            self.send_header("Location", "/redirects")
            self.end_headers()
            return
        self.send_response(200)
        self.end_headers()
        if self.path == "/release":
            self.wfile.write(json.dumps({**ANSWER, "body": "é" * 125_000}).encode())
            return
        piece = b" " if self.path == "/drips" else bytes(1024 * 1024)
        try:
            while True:
                self.wfile.write(piece)
                time.sleep(0.05 if self.path == "/drips" else 0)
        except OSError:
            pass  # LedFx left

    @override
    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[ThreadingHTTPServer]:
    monkeypatch.setenv("IS_RELEASE", "true")
    _Answers.asked = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Answers)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize(
    ("path", "status"),
    [
        ("release", "available"),
        ("drips", "check_failed"),
        ("floods", "check_failed"),
        ("redirects", "check_failed"),
    ],
)
def test_no_answer_holds_a_look_up(
    server: ThreadingHTTPServer,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    status: str,
) -> None:
    """The longest notes fit. What never ends has a limit in time and in size."""
    monkeypatch.setattr(signed_update, "LIST_SECONDS", 1)
    source = UpdateSource(f"http://127.0.0.1:{server.server_port}/{path}", "", "", {})
    monkeypatch.setattr(updates, "update_source", lambda: source)
    started = time.monotonic()
    assert check_for_update(offline=False, turned_on=True).status == status
    assert time.monotonic() - started < 5
    assert _Answers.asked <= 11


@pytest.mark.parametrize(
    ("built", "released"),
    [("true", True), ("True", True), ("false", False), ("", False), (None, False)],
)
def test_a_build_that_doesnt_say_so_is_no_release(
    monkeypatch: pytest.MonkeyPatch, built: str | None, released: bool
) -> None:
    """A Docker image that somebody builds has IS_RELEASE empty."""
    monkeypatch.delenv("IS_RELEASE", raising=False)
    if built is not None:
        monkeypatch.setenv("IS_RELEASE", built)
    assert updates.is_release() is released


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


# --- who may ask GitHub -----------------------------------------------------------


def test_a_new_ledfx_has_no_answer() -> None:
    assert fake_ledfx().config.check_for_updates is None


@pytest.mark.parametrize("answer", [None, False])
async def test_without_a_yes_only_a_person_makes_ledfx_ask(
    ledfx: MagicMock, github: GitHub, answer: bool | None
) -> None:
    ledfx.config.check_for_updates = answer
    ledfx.updates.setting_changed()
    not_asked = UpdateCheck("turned_off", None)
    assert ledfx.updates.look() == not_asked
    assert await ledfx.updates.look_for_client(asked_by_user=False) == not_asked
    assert ledfx.updates.known()[:4] == ("turned_off", None, None, False)
    assert github.asked == 0

    found = await ledfx.updates.look_for_client(asked_by_user=True)
    assert found == UpdateCheck("available", github.latest)
    # A page that reads it anew shows the same.
    assert ledfx.updates.known().status == "available"
    # That was no yes to more.
    assert ledfx.updates.look() == not_asked
    assert await ledfx.updates.look_for_client(asked_by_user=False) == not_asked
    assert github.asked == 1


@pytest.mark.parametrize("answer", [None, False])
async def test_a_look_of_a_person_that_fails_shows_too(
    ledfx: MagicMock, github: GitHub, answer: bool | None
) -> None:
    ledfx.config.check_for_updates = answer
    github.latest = None
    ledfx.updates.look(asked_by_user=True)
    assert ledfx.updates.known()[:4] == ("check_failed", None, None, True)


async def test_with_a_yes_a_client_may_ask_by_itself(
    ledfx: MagicMock, github: GitHub
) -> None:
    check = await ledfx.updates.look_for_client(asked_by_user=False)
    assert check.status == "available"


async def test_whoever_turns_it_off_is_offered_nothing_any_more(
    ledfx: MagicMock, github: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(updates, "FRESH_SECONDS", 60)
    ledfx.updates.look()
    ledfx.config.check_for_updates = False
    ledfx.updates.setting_changed()
    assert ledfx.updates.known()[:4] == ("turned_off", None, None, False)
    ledfx.updates.look(asked_by_user=True)
    assert github.asked == 2
    assert ledfx.updates.known().status == "available"


async def test_a_look_of_ledfx_that_ends_after_it_was_turned_off_counts_no_more(
    ledfx: MagicMock, github: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    def turned_off_meanwhile() -> Release:
        ledfx.config.check_for_updates = False
        return github()

    signed_package = MagicMock()
    monkeypatch.setattr(updates, "signed_package", signed_package)
    monkeypatch.setattr(ledfx.updates, "why_not_to_install", lambda: None)
    monkeypatch.setattr(updates, "_latest_release", turned_off_meanwhile)
    ledfx.updates.look()
    assert ledfx.updates.known().status == "turned_off"
    assert ledfx.updates._checking_list is None
    signed_package.assert_not_called()


@pytest.mark.parametrize("name", ["SUPERVISOR_SOCKET", "SUPERVISOR_TOKEN"])
async def test_as_an_app_of_home_assistant_ledfx_never_looks_by_itself(
    github: GitHub, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """Home Assistant offers the update itself. The yes can come from elsewhere: the
    settings, --check-for-updates or a config from another computer."""
    monkeypatch.setenv(name, "x")
    ledfx = fake_ledfx({"check_for_updates": True})
    ledfx.loop = asyncio.get_running_loop()
    ledfx.events = Events(ledfx)
    what_ledfx_knows = Updates(ledfx)
    not_asked = UpdateCheck("turned_off", None)
    assert what_ledfx_knows.look() == not_asked
    assert await what_ledfx_knows.look_for_client(asked_by_user=False) == not_asked
    assert what_ledfx_knows.known().status == "turned_off"
    assert github.asked == 0
    # A person gets an answer there too.
    found = await what_ledfx_knows.look_for_client(asked_by_user=True)
    assert found.status == what_ledfx_knows.known().status == "available"


class SlowGitHub:
    """Answers once it may."""

    def __init__(self, github: GitHub) -> None:
        self.github = github
        self.asked = threading.Event()
        self.may_answer = threading.Event()

    def __call__(self) -> Release:
        self.asked.set()
        assert self.may_answer.wait(5)
        return self.github()


@pytest.fixture
def slow_github(
    github: GitHub, monkeypatch: pytest.MonkeyPatch
) -> Iterator[SlowGitHub]:
    slow = SlowGitHub(github)
    monkeypatch.setattr(updates, "_latest_release", slow)
    yield slow
    slow.may_answer.set()


@pytest.mark.parametrize("in_time", [True, False])
async def test_a_look_that_a_client_began_itself_counts_no_more_once_it_is_turned_off(
    ledfx: MagicMock,
    slow_github: SlowGitHub,
    monkeypatch: pytest.MonkeyPatch,
    in_time: bool,
) -> None:
    monkeypatch.setattr(updates, "LONGEST_CHECK_SECONDS", 5 if in_time else 0.05)
    looking = asyncio.create_task(ledfx.updates.look_for_client(asked_by_user=False))
    await asyncio.to_thread(slow_github.asked.wait, 5)
    ledfx.config.check_for_updates = False
    ledfx.updates.setting_changed()
    if in_time:
        slow_github.may_answer.set()
    await looking
    assert ledfx.updates.known().status == "turned_off"


async def test_a_person_gets_an_answer_beside_such_a_look(
    ledfx: MagicMock, slow_github: SlowGitHub
) -> None:
    of_client = asyncio.create_task(ledfx.updates.look_for_client(asked_by_user=False))
    await asyncio.to_thread(slow_github.asked.wait, 5)
    of_person = asyncio.create_task(ledfx.updates.look_for_client(asked_by_user=True))
    await asyncio.sleep(0)
    ledfx.config.check_for_updates = False
    ledfx.updates.setting_changed()
    slow_github.may_answer.set()
    assert (await of_person).status == (await of_client).status == "available"
    assert ledfx.updates.known().status == "available"
    # The other one can have ended without an answer by then, so it isn't shared.
    assert slow_github.github.asked == 2


async def test_a_build_that_is_no_release_says_so_first(
    ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """There is nothing to ask the user then."""
    monkeypatch.setenv("IS_RELEASE", "false")
    ledfx.config.check_for_updates = None
    assert ledfx.updates.known().status == "not_a_release"


# --- when GitHub is asked ---------------------------------------------------------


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
    assert await ledfx.updates.look_for_client(asked_by_user=True) == first
    assert github.asked == 2
    ledfx.offline_mode = True
    assert ledfx.updates.look().status == "offline"


async def test_clients_that_ask_at_the_same_time_share_one_look(
    ledfx: MagicMock, github: GitHub
) -> None:
    looks = [ledfx.updates.look_for_client(asked_by_user=True) for _ in range(5)]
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
        raise OSError("no network")

    monkeypatch.setattr(updates, "_latest_release", hang)
    try:
        monkeypatch.setattr(updates, "LONGEST_CHECK_SECONDS", 0.05)
        first = asyncio.create_task(ledfx.updates.look_for_client(asked_by_user=True))
        await asyncio.sleep(0)  # its time runs
        monkeypatch.setattr(updates, "LONGEST_CHECK_SECONDS", 0.5)
        second = asyncio.create_task(ledfx.updates.look_for_client(asked_by_user=True))
        assert (await first).status == "check_failed"

        monkeypatch.setattr(updates, "_latest_release", github)
        assert (
            await ledfx.updates.look_for_client(asked_by_user=True)
        ).status == "available"
        assert not second.done()
        assert (await second).status == "check_failed"
        assert ledfx.updates.known().last_check_failed is False
    finally:
        answers.set()


async def test_an_older_look_doesnt_write_over_a_newer_answer(
    ledfx: MagicMock, github: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The daily look hangs, a client gets an answer, and then the first fails."""
    begun, answers = threading.Event(), threading.Event()

    def hang() -> Release:
        begun.set()
        answers.wait(10)
        raise OSError("no network")

    monkeypatch.setattr(updates, "_latest_release", hang)
    daily = asyncio.create_task(asyncio.to_thread(ledfx.updates.look))
    try:
        assert await asyncio.to_thread(begun.wait, 5)
        monkeypatch.setattr(updates, "_latest_release", github)
        assert (
            await ledfx.updates.look_for_client(asked_by_user=True)
        ).status == "available"
    finally:
        answers.set()
    assert (await daily).status == "check_failed"
    assert ledfx.updates.known().last_check_failed is False


async def test_an_answer_that_comes_after_the_client_left_still_counts(
    ledfx: MagicMock, github: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As on a slow line."""
    answers, remembered = threading.Event(), threading.Event()

    def slowly() -> Release:
        answers.wait(10)
        return github()

    monkeypatch.setattr(updates, "_latest_release", slowly)
    monkeypatch.setattr(updates, "LONGEST_CHECK_SECONDS", 0.05)
    assert (
        await ledfx.updates.look_for_client(asked_by_user=True)
    ).status == "check_failed"
    assert ledfx.updates.known().last_check_failed is True

    def hear(_event: ResourceChangedEvent) -> None:
        remembered.set()

    ledfx.events.add_listener(hear, Event.RESOURCE_CHANGED)
    answers.set()
    async with asyncio.timeout(5):
        while not remembered.is_set():
            await asyncio.sleep(0.01)
    assert ledfx.updates.known().status == "available"
    assert ledfx.updates.known().last_check_failed is False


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


@pytest.mark.parametrize("before", [None, False])
async def test_ledfx_looks_when_somebody_turns_it_on(
    ledfx: MagicMock, github: GitHub, before: bool | None
) -> None:
    ledfx.config.check_for_updates = before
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
        ledfx.updates._remember(
            updates._Look(1, asked_by_user=False), UpdateCheck("turned_off", None)
        )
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
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    program = tmp_path / "LedFx" / "current"
    program.mkdir(parents=True)
    monkeypatch.setattr(sys, "executable", str(program / "LedFx.exe"))
    monkeypatch.setenv("IS_RELEASE", "true")

    def why_not(
        kind: InstallationKind = "windows_setup",
        offline: bool = False,
        config_dir: Path = tmp_path,
    ) -> Told | None:
        return why_not_to_install(kind, offline=offline, config_dir=str(config_dir))

    assert why_not() is None
    assert why_not("docker") is INSTALLED_OTHERWISE
    assert why_not(offline=True) is NOT_WHILE_OFFLINE
    assert why_not(config_dir=program / "settings") is SETTINGS_IN_THE_WAY
    monkeypatch.setenv("IS_RELEASE", "false")
    assert why_not() is ONLY_A_RELEASE


class SignedLists:
    """The signed list of each release: LedFx takes it, or refuses it."""

    def __init__(self) -> None:
        self.refuses = False
        self.asked: list[str] = []
        self.answers = threading.Event()
        self.answers.set()

    def __call__(self, version: str) -> SignedPackage:
        self.asked.append(version)
        assert self.answers.wait(5)
        if self.refuses:
            raise NotReady(NOT_ACCEPTED(version=version))
        return signed(version)


def signed(version: str) -> SignedPackage:
    return SignedPackage(version, version, package_name(version), 1, "0" * 64)


@pytest.fixture
def lists(
    github: GitHub, ledfx: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> SignedLists:
    """LedFx is one that the setup installed."""
    ledfx.config_dir = str(tmp_path)
    monkeypatch.setattr(updates, "installation_kind", lambda: "windows_setup")
    lists = SignedLists()
    monkeypatch.setattr(updates, "signed_package", lists)
    return lists


async def look_and_check(ledfx: MagicMock) -> KnownUpdate:
    """What LedFx knows once it has looked and has checked the list."""
    await asyncio.to_thread(ledfx.updates.look)
    checking: threading.Thread | None = ledfx.updates._checking_list
    if checking is not None:
        await asyncio.to_thread(checking.join, 5)
    return ledfx.updates.known()


async def test_ledfx_can_install_a_release_once_it_has_checked_its_list(
    ledfx: MagicMock, lists: SignedLists
) -> None:
    lists.answers.clear()
    await asyncio.to_thread(ledfx.updates.look)
    known = ledfx.updates.known()
    assert (known.status, known.package) == ("available", None)
    assert known.no_package is BEING_CHECKED

    def let_it_answer() -> None:
        lists.answers.set()
        ledfx.updates._checking_list.join(5)

    assert await notices(ledfx, let_it_answer) == 1
    known = ledfx.updates.known()
    assert (known.package, known.no_package) == (signed("99.0.0"), None)

    await look_and_check(ledfx)
    assert lists.asked == ["99.0.0"]  # it knows that one


async def test_a_list_that_ledfx_refuses_says_why_and_is_checked_again(
    ledfx: MagicMock, lists: SignedLists
) -> None:
    lists.refuses = True
    known = await look_and_check(ledfx)
    assert (known.status, known.package) == ("available", None)
    assert known.no_package == NOT_ACCEPTED(version="99.0.0")
    lists.refuses = False
    assert (await look_and_check(ledfx)).package == signed("99.0.0")


async def test_ledfx_says_that_it_checks_a_refused_list_again(
    ledfx: MagicMock, lists: SignedLists
) -> None:
    lists.refuses = True
    await look_and_check(ledfx)
    lists.answers.clear()

    def look_again() -> None:
        ledfx.updates.look()

    # That it has looked, and that it checks the list.
    assert await notices(ledfx, look_again) == 2
    assert ledfx.updates.known().no_package is BEING_CHECKED

    def refuse_again() -> None:
        lists.answers.set()
        ledfx.updates._checking_list.join(5)

    assert await notices(ledfx, refuse_again) == 1
    assert ledfx.updates.known().no_package == NOT_ACCEPTED(version="99.0.0")


async def test_a_check_that_breaks_is_not_the_last_word(
    ledfx: MagicMock, lists: SignedLists, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(updates, "signed_package", MagicMock(side_effect=KeyError))
    known = await look_and_check(ledfx)
    assert isinstance(known.no_package, Message)
    assert known.no_package.key == "update_not_downloaded"


async def test_a_release_that_comes_out_during_the_check_is_checked_too(
    ledfx: MagicMock, github: GitHub, lists: SignedLists
) -> None:
    lists.answers.clear()
    await asyncio.to_thread(ledfx.updates.look)
    github.latest = release("99.1.0")
    await asyncio.to_thread(ledfx.updates.look)
    lists.answers.set()
    await asyncio.to_thread(ledfx.updates._checking_list.join, 5)
    assert ledfx.updates.known().package == signed("99.1.0")
    assert lists.asked == ["99.0.0", "99.1.0"]


async def test_a_newer_release_has_a_list_of_its_own(
    ledfx: MagicMock, github: GitHub, lists: SignedLists
) -> None:
    await look_and_check(ledfx)
    github.latest = release("99.1.0")
    assert (await look_and_check(ledfx)).package == signed("99.1.0")
    github.latest = release(updates.PROJECT_VERSION)
    known = await look_and_check(ledfx)
    assert (known.package, known.no_package) == (None, NONE_KNOWN)


async def test_no_list_is_read_where_ledfx_cant_install_it(
    ledfx: MagicMock, lists: SignedLists, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(updates, "installation_kind", lambda: "windows_zip")
    assert (await look_and_check(ledfx)).status == "available"
    assert not lists.asked


async def test_the_package_to_install_is_that_of_the_release_offered_now(
    ledfx: MagicMock,
    github: GitHub,
    lists: SignedLists,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # GitHub is asked again, however new the last answer is.
    monkeypatch.setattr(updates, "FRESH_SECONDS", 60)
    await look_and_check(ledfx)
    github.latest = release("99.1.0")
    assert await ledfx.updates.package_to_install() == signed("99.1.0")

    # We call it back.
    github.latest = release(updates.PROJECT_VERSION)
    with pytest.raises(Conflict) as gone:
        await ledfx.updates.package_to_install()
    assert gone.value.message == NONE_KNOWN


@pytest.mark.parametrize("answer", [None, False])
async def test_whoever_installs_a_release_needs_no_yes(
    ledfx: MagicMock, github: GitHub, lists: SignedLists, answer: bool | None
) -> None:
    ledfx.config.check_for_updates = answer
    ledfx.updates.setting_changed()
    await ledfx.updates.look_for_client(asked_by_user=True)
    # GitHub is asked again here too, or LedFx would install one that we called back.
    github.latest = release("99.1.0")
    assert await ledfx.updates.package_to_install() == signed("99.1.0")


async def test_who_installs_a_release_waits_for_a_slow_github(
    ledfx: MagicMock,
    github: GitHub,
    lists: SignedLists,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def slowly() -> Release:
        time.sleep(0.2)
        return github()

    monkeypatch.setattr(updates, "_latest_release", slowly)
    monkeypatch.setattr(updates, "LONGEST_CHECK_SECONDS", 0.05)
    assert await ledfx.updates.package_to_install() == signed("99.0.0")


async def test_who_installs_a_release_waits_for_the_check_of_its_list(
    ledfx: MagicMock, lists: SignedLists
) -> None:
    lists.answers.clear()
    installing = asyncio.create_task(ledfx.updates.package_to_install())
    await until(lambda: lists.asked)
    await asyncio.sleep(0.05)
    assert not installing.done()
    lists.answers.set()
    assert await installing == signed("99.0.0")


async def test_there_is_no_package_to_install_without_an_answer_of_github(
    ledfx: MagicMock, github: GitHub, lists: SignedLists
) -> None:
    await look_and_check(ledfx)
    github.latest = None
    with pytest.raises(NotReady) as unknown:
        await ledfx.updates.package_to_install()
    assert unknown.value.message is not None
    assert unknown.value.message.key == "update_no_answer"


async def test_there_is_no_package_to_install_with_offline(
    ledfx: MagicMock, github: GitHub, lists: SignedLists
) -> None:
    ledfx.offline_mode = True
    with pytest.raises(Conflict) as offline:
        await ledfx.updates.package_to_install()
    assert offline.value.message == NOT_WHILE_OFFLINE
    assert github.asked == 0
