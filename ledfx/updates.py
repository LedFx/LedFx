"""The look for a newer LedFx release, and what LedFx knows since the last one."""

import asyncio
import datetime
import logging
import os
import random
import re
import threading
import time
import urllib.request
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC
from functools import partial
from http.client import HTTPException
from typing import TYPE_CHECKING, Literal, NamedTuple
from urllib.parse import urlsplit

from packaging.version import Version
from pydantic import AwareDatetime, BaseModel

from ledfx.consts import PROJECT_VERSION
from ledfx.events import Resource, ResourceChangedEvent
from ledfx.installation import InstallationKind
from ledfx.loop_thread import (
    assert_loop_thread,
    on_a_daemon_thread,
    start_on_a_daemon_thread,
)
from ledfx.messages import Message, Told
from ledfx.utilities.security_utils import (
    Server,
    error_for_log,
    safe_urlopen_within,
)

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

# How long a client waits. An answer that comes later still counts.
LONGEST_CHECK_SECONDS = 3.0
# How long GitHub's answer may take in all, on a slow line too, and how large it may
# be. The notes of a release have 125,000 characters at most.
ANSWER_SECONDS = 15.0
MAX_ANSWER_BYTES = 1024 * 1024

# The longest time to the next look, and to the next one after a look that failed:
# LedFx often starts before the network is there.
DAY_SECONDS = 24 * 60 * 60
RETRY_SECONDS = 60 * 60
# Each time is up to a tenth shorter, by chance: LedFx that started together, as
# after a power cut, don't all ask in the same minute.
SHORTEST_PART = 0.9

# GitHub answers an address 60 times an hour. An answer this young is given again.
FRESH_SECONDS = 60

# The page reads the notes each time it opens, and those of a large release have
# 60,000 characters. It links to all of them.
LONGEST_NOTES = 4000
# So much Markdown has enough text for that. More would only take time.
LONGEST_MARKDOWN = 5 * LONGEST_NOTES

_LATEST_RELEASE = "https://api.github.com/repos/LedFx/LedFx/releases/latest"

UpdateStatus = Literal[
    "offline",
    "turned_off",
    "not_a_release",
    "not_checked",
    "check_failed",
    "up_to_date",
    "available",
]

# The kinds of installation in which LedFx can install an update. The updater will
# add windows_setup (#3498).
UPDATE_THEMSELVES: frozenset[InstallationKind] = frozenset()

# Why it can't install one.
INSTALLED_OTHERWISE = Message(
    "update_not_in_this_installation",
    "LedFx can't update itself in the way that it was installed here.",
)
NOT_WHILE_OFFLINE = Message(
    "update_not_while_offline",
    "LedFx was started with --offline, so it can't get an update.",
)
ONLY_A_RELEASE = Message(
    "update_only_for_releases",
    "This LedFx is not a release, so it can't update itself.",
)


class Release(NamedTuple):
    version: str
    published_at: datetime.datetime
    url: str
    # What is new, as plain text: the beginning, up to LONGEST_NOTES.
    notes: str

    @property
    def age_days(self) -> int:
        return (datetime.datetime.now(UTC) - self.published_at).days


class UpdateCheck(NamedTuple):
    """What came of one look."""

    status: UpdateStatus
    # The latest release, or None when LedFx didn't ask or got no answer.
    latest: Release | None


class KnownUpdate(NamedTuple):
    """What LedFx knows without asking."""

    status: UpdateStatus
    # The latest release that GitHub named. A look that fails leaves it as it is.
    latest: Release | None
    checked_at: datetime.datetime | None
    last_check_failed: bool


def is_release() -> bool:
    """Whether this LedFx was built as a release: its build sets IS_RELEASE."""
    return os.getenv("IS_RELEASE", "").lower() not in ("", "false")


def why_not_to_install(kind: InstallationKind, *, offline: bool) -> Told | None:
    """Why this LedFx can't install an update itself, or None when it can."""
    if kind not in UPDATE_THEMSELVES:
        return INSTALLED_OTHERWISE
    if offline:
        return NOT_WHILE_OFFLINE
    if not is_release():
        return ONLY_A_RELEASE
    return None


def why_not_to_look(*, offline: bool, turned_on: bool) -> UpdateStatus | None:
    """Why LedFx doesn't ask GitHub, or None when it may."""
    if offline:
        return "offline"
    if not turned_on:
        return "turned_off"
    if not is_release():
        return "not_a_release"
    return None


_NOT_LOOKING: dict[UpdateStatus, str] = {
    "offline": "LedFx runs with --offline",
    "turned_off": "it is turned off in the settings",
    "not_a_release": "not a release",
}


def check_for_update(*, offline: bool, turned_on: bool) -> UpdateCheck:
    """Ask GitHub for the latest release, unless LedFx runs with --offline, is
    not a release, or the setting check_for_updates is not turned_on. Blocks for up
    to ANSWER_SECONDS, and longer if no DNS server answers: never on the loop."""
    why_not = why_not_to_look(offline=offline, turned_on=turned_on)
    if why_not is not None:
        _LOGGER.info("Not checking for updates: %s.", _NOT_LOOKING[why_not])
        return UpdateCheck(why_not, None)
    _LOGGER.info("Checking for updates...")
    try:
        latest = _latest_release()
    # A ValueError: an answer that isn't GitHub's, as from a hotel's network.
    except (OSError, HTTPException, ValueError) as error:
        _LOGGER.warning("Unable to get update information: %s", error_for_log(error))
        return UpdateCheck("check_failed", None)
    status = _status_with(latest)
    if status == "available":
        _LOGGER.warning(
            "New version of LedFx available: %s - %s", latest.version, latest.url
        )
    else:
        _LOGGER.info("LedFx is up to date.")
    return UpdateCheck(status, latest)


def _status_with(latest: Release) -> UpdateStatus:
    """GitHub's latest release can be older than this LedFx: this one is a release
    candidate, or we called a release back."""
    newer = Version(latest.version) > Version(PROJECT_VERSION)
    return "available" if newer else "up_to_date"


class _GitHubsRelease(BaseModel):
    """What LedFx reads of GitHub's answer."""

    tag_name: str
    published_at: AwareDatetime
    html_url: str
    body: str | None = None


def _latest_release() -> Release:
    release = _GitHubsRelease.model_validate_json(_download(_LATEST_RELEASE))
    version = release.tag_name.removeprefix("v")
    Version(version)  # raises a ValueError if it is none
    return Release(
        version=version,
        published_at=release.published_at,
        url=release.html_url,
        notes=_plain_beginning_of(release.body or ""),
    )


def _download(address: str) -> bytes:
    """GitHub's answer. One that is too large is cut, and then it is no JSON."""
    # GitHub wants a name. Python's own would tell its version.
    request = urllib.request.Request(address, headers={"User-Agent": "LedFx"})
    with safe_urlopen_within(
        ANSWER_SECONDS,
        request,
        max_bytes=MAX_ANSWER_BYTES,
        allow_private=True,  # a proxy may answer for GitHub
        # The address is LedFx's own, so it may be on this computer, as in a test.
        own_server=_server_of(address),
    ) as response:
        return response.read(MAX_ANSWER_BYTES)


def _server_of(address: str) -> Server:
    parts = urlsplit(address)
    default_port = 443 if parts.scheme == "https" else 80
    return parts.hostname or "", parts.port or default_port


# The Markdown that our release notes use, and what stays of it. Each pattern stops at
# the next one of its kind: a text full of them takes no longer than another.
_MARKDOWN = (
    (re.compile(r"!?\[([^\[\]]*)\]\([^()\s]*\)"), r"\1"),  # links and pictures
    (re.compile(r"^#+ +", re.MULTILINE), ""),
    (re.compile(r"^( *)\* ", re.MULTILINE), r"\1- "),
    (re.compile(r"\*\*(.+?)\*\*"), r"\1"),
    (re.compile(r"`([^`\n]+)`"), r"\1"),
    (re.compile(r"\n{3,}"), "\n\n"),
)


def _plain_beginning_of(markdown: str) -> str:
    """The first whole lines of the notes, up to LONGEST_NOTES, as plain text."""
    text = _first_lines(markdown.replace("\r\n", "\n"), LONGEST_MARKDOWN)
    text = _without_comments(text)
    for markup, kept in _MARKDOWN:
        text = markup.sub(kept, text)
    return _first_lines(text.strip(), LONGEST_NOTES)


def _first_lines(text: str, longest: int) -> str:
    """The first whole lines of text, up to the longest number of characters."""
    if len(text) <= longest:
        return text
    lines, _, _ = text[: longest + 1].rpartition("\n")
    return lines.rstrip() or text[:longest]


def _without_comments(markdown: str) -> str:
    text, *others = markdown.split("<!--")
    return text + "".join(other.partition("-->")[2] for other in others)


class Updates:
    """What LedFx knows about its newest release, and when it looks again.

    Safe from any thread, as the tray looks from its own, except where it says
    loop only.
    """

    def __init__(self, ledfx: "LedFxCore") -> None:
        self._ledfx = ledfx
        # Guards what LedFx knows, and what it told of it.
        self._lock = threading.Lock()
        self._latest: Release | None = None
        self._checked_at: datetime.datetime | None = None
        self._last_check_failed = False
        # Looks have numbers, and can end in another order than they began: an older
        # one doesn't write over what a newer one found.
        self._looks_begun = 0
        self._known_by_look = 0
        # Until then nobody has to ask again, by the monotonic clock.
        self._fresh_until = 0.0
        self._told = self._known()
        # check_for_updates, as of its last change.
        self._was_on = ledfx.config.check_for_updates
        self._turned_on = asyncio.Event()
        # The look that clients wait for, with its number.
        self._looking: tuple[int, asyncio.Future[UpdateCheck]] | None = None

    def known(self) -> KnownUpdate:
        """What LedFx knows. It asks nobody."""
        with self._lock:
            return self._known()

    def _known(self) -> KnownUpdate:
        why_not = why_not_to_look(
            offline=self._ledfx.offline_mode,
            turned_on=self._ledfx.config.check_for_updates,
        )
        if why_not is not None:
            return KnownUpdate(why_not, None, None, False)
        if self._latest is not None:
            status = _status_with(self._latest)
        else:
            status = "check_failed" if self._last_check_failed else "not_checked"
        return KnownUpdate(
            status, self._latest, self._checked_at, self._last_check_failed
        )

    def look(self, *, asked_by_user: bool = False) -> UpdateCheck:
        """Look now, and remember what came of it. Somebody who asks for it in the
        tray menu gets an answer with check_for_updates off too. Blocks: never on
        the loop."""
        return self._look(self._begin_look(), asked_by_user=asked_by_user)

    def _begin_look(self) -> int:
        with self._lock:
            self._looks_begun += 1
            return self._looks_begun

    def _look(self, number: int, *, asked_by_user: bool = False) -> UpdateCheck:
        offline = self._ledfx.offline_mode
        turned_on = asked_by_user or self._ledfx.config.check_for_updates
        if why_not_to_look(offline=offline, turned_on=turned_on) is None:
            fresh = self._fresh_answer()
            if fresh is not None:
                return fresh
        check = check_for_update(offline=offline, turned_on=turned_on)
        self._remember(number, check)
        return check

    async def look_for_client(self) -> UpdateCheck:
        """look, for a client, which has its answer within LONGEST_CHECK_SECONDS,
        and which LedFx's exit doesn't wait for longer. Clients that ask at the
        same time share one look. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        if self._looking is None or self._looking[1].done():
            number = self._begin_look()
            look = partial(self._look, number)
            self._looking = (
                number,
                start_on_a_daemon_thread(
                    asyncio.get_running_loop(), look, "update check"
                ),
            )
        number, looking = self._looking
        try:
            async with asyncio.timeout(LONGEST_CHECK_SECONDS):
                return await asyncio.shield(looking)
        except TimeoutError:
            _LOGGER.warning("Unable to get update information: no answer in time")
            if self._looking is not None and self._looking[0] == number:
                self._looking = None  # the next client doesn't wait for this one
            failed = UpdateCheck("check_failed", None)
            self._remember(number, failed)
            return failed

    async def look_every_day(self, look: Callable[[], object]) -> None:
        """Call look now, then about once a day, and when somebody turns
        check_for_updates on. After a look that failed, again within the hour.
        look runs on a thread of its own. Never ends by itself. Loop only."""
        while True:
            try:
                await on_a_daemon_thread(look, "update check")
            except Exception:
                _LOGGER.exception("The look for updates failed")
            with suppress(TimeoutError):
                async with asyncio.timeout(self._seconds_to_the_next_look()):
                    await self._turned_on.wait()
            self._turned_on.clear()

    def _seconds_to_the_next_look(self) -> float:
        longest = RETRY_SECONDS if self.known().last_check_failed else DAY_SECONDS
        return longest * random.uniform(SHORTEST_PART, 1)

    def setting_changed(self) -> None:
        """Somebody set check_for_updates. Loop only."""
        was_on, self._was_on = self._was_on, self._ledfx.config.check_for_updates
        self._tell()
        if self._was_on and not was_on:
            self._turned_on.set()

    def _fresh_answer(self) -> UpdateCheck | None:
        with self._lock:
            if self._latest is None or time.monotonic() >= self._fresh_until:
                return None
            return UpdateCheck(_status_with(self._latest), self._latest)

    def _remember(self, number: int, check: UpdateCheck) -> None:
        """Keep what the look with this number found, unless a newer one ended
        already. A client can give up a look that then has its answer after all."""
        has_answer = check.latest is not None
        with self._lock:
            is_newer = number > self._known_by_look
            is_late_answer = number == self._known_by_look and has_answer
            asked = has_answer or check.status == "check_failed"
            if asked and (is_newer or is_late_answer):
                self._known_by_look = number
                self._keep(check)
        self._tell()

    def _keep(self, check: UpdateCheck) -> None:
        if check.latest is None:
            self._last_check_failed = True
            self._fresh_until = 0.0
        else:
            self._latest = check.latest
            self._checked_at = datetime.datetime.now(UTC)
            self._last_check_failed = False
            self._fresh_until = time.monotonic() + FRESH_SECONDS

    def _tell(self) -> None:
        """Tell who follows it, if what LedFx knows has changed."""
        with self._lock:
            known = self._known()
            if known == self._told:
                return
            self._told = known
        self._ledfx.events.fire_event(ResourceChangedEvent(Resource.UPDATE, None))
