"""The look for a newer LedFx release, and what LedFx knows since the last one."""

import asyncio
import datetime
import logging
import os
import random
import re
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC
from functools import partial
from http.client import HTTPException
from typing import TYPE_CHECKING, Literal, NamedTuple

from packaging.version import Version
from pydantic import AwareDatetime, BaseModel, TypeAdapter

from ledfx.consts import PROJECT_VERSION
from ledfx.errors import Conflict, LedFxError, NotReady
from ledfx.events import Resource, ResourceChangedEvent
from ledfx.installation import (
    InstallationKind,
    installation_kind,
    is_home_assistant_app,
)
from ledfx.log_records import VersionText
from ledfx.loop_thread import (
    assert_loop_thread,
    on_a_daemon_thread,
    start_on_a_daemon_thread,
)
from ledfx.messages import Message, Told
from ledfx.self_update import LastInstall, is_replaced_by_updates
from ledfx.signed_update import (
    LIST_SECONDS,
    NOT_DOWNLOADED,
    download_from_github,
    signed_package,
)
from ledfx.update_list import SignedPackage, list_name, update_source
from ledfx.utilities.security_utils import error_for_log

if TYPE_CHECKING:
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

# How long a client waits. An answer that comes later still counts.
LONGEST_CHECK_SECONDS = 3.0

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

UpdateStatus = Literal[
    "offline",
    "turned_off",
    "not_a_release",
    "not_checked",
    "check_failed",
    "up_to_date",
    "available",
]

# The kinds of installation in which LedFx can install an update.
UPDATE_THEMSELVES: frozenset[InstallationKind] = frozenset({"windows_setup"})

# Why it can't install one.
INSTALLED_OTHERWISE = Message(
    "update_not_in_this_installation",
    "LedFx can't update itself when it's installed this way.",
)
NOT_WHILE_OFFLINE = Message(
    "update_not_while_offline",
    "LedFx was started with --offline, so it can't download updates.",
)
ONLY_A_RELEASE = Message(
    "update_only_for_releases",
    "This copy of LedFx isn't a release, so it can't update itself.",
)
SETTINGS_IN_THE_WAY = Message(
    "update_settings_in_the_way",
    "LedFx's settings are in the program folder, which an update replaces. Move them "
    "to another folder, and start LedFx with -c followed by that folder.",
)
NONE_KNOWN = Message("update_none_known", "LedFx doesn't know of a newer version.")
BEING_CHECKED = Message("update_being_checked", "LedFx is checking the new version.")
_NO_ANSWER = Message(
    "update_no_answer",
    "LedFx can't check GitHub for the latest version right now. Check the internet "
    "connection of the computer LedFx runs on, then try again.",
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
    # What installs latest, once LedFx has checked its signed list.
    package: SignedPackage | None = None
    # Why there is no package. None when there is one.
    no_package: Told | None = NONE_KNOWN


class _CheckedList(NamedTuple):
    """What came of the signed list of one version."""

    version: str
    package: SignedPackage | None
    refused: Told | None


class _Look(NamedTuple):
    number: int
    asked_by_user: bool  # so it counts without a yes too


def is_release() -> bool:
    """Whether this LedFx was built as a release: its build sets IS_RELEASE."""
    return os.getenv("IS_RELEASE", "").lower() not in ("", "false")


def why_not_to_install(
    kind: InstallationKind, *, offline: bool, config_dir: str
) -> Told | None:
    """Why this LedFx can't install any update itself, or None when it can."""
    if kind not in UPDATE_THEMSELVES:
        return INSTALLED_OTHERWISE
    if offline:
        return NOT_WHILE_OFFLINE
    if not is_release():
        return ONLY_A_RELEASE
    if is_replaced_by_updates(config_dir):
        return SETTINGS_IN_THE_WAY
    return None


def why_not_to_look(*, offline: bool, turned_on: bool) -> UpdateStatus | None:
    """Why LedFx doesn't ask GitHub, or None when it may."""
    if offline:
        return "offline"
    if not is_release():
        return "not_a_release"
    if not turned_on:
        return "turned_off"
    return None


_NOT_LOOKING: dict[UpdateStatus, str] = {
    "offline": "LedFx runs with --offline",
    "turned_off": "LedFx doesn't look by itself here",
    "not_a_release": "not a release",
}


def check_for_update(*, offline: bool, turned_on: bool) -> UpdateCheck:
    """Ask GitHub for the latest release, unless LedFx runs with --offline, is
    not a release, or the setting check_for_updates is not turned_on. Blocks for up
    to LIST_SECONDS, twice that in a candidate, and longer if no DNS server answers:
    never on the loop."""
    why_not = why_not_to_look(offline=offline, turned_on=turned_on)
    if why_not is not None:
        _LOGGER.info("Not checking for updates: %s.", _NOT_LOOKING[why_not])
        return UpdateCheck(why_not, None)
    _LOGGER.info("Checking for updates...")
    try:
        latest = _newest_release()
    # A ValueError: an answer that isn't GitHub's, as from a hotel's network.
    except (OSError, HTTPException, ValueError) as error:
        _LOGGER.warning("Unable to get update information: %s", error_for_log(error))
        return UpdateCheck("check_failed", None)
    status = _status_with(latest)
    if status == "available":
        _LOGGER.warning(
            "New version of LedFx available: %s - %s",
            VersionText(latest.version),
            latest.url,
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

    def read(self) -> Release:
        version = self.tag_name.removeprefix("v")
        Version(version)  # raises a ValueError if it is none
        return Release(
            version=version,
            published_at=self.published_at,
            url=self.html_url,
            notes=_plain_beginning_of(self.body or ""),
        )


class _GitHubsFile(BaseModel):
    name: str


class _ListedRelease(_GitHubsRelease):
    draft: bool
    assets: list[_GitHubsFile]


_RELEASES = TypeAdapter(list[_ListedRelease])


def _newest_release() -> Release:
    """GitHub's latest release, which is never a candidate. Only a LedFx that is a
    candidate itself also finds the next one, and only until the final version is out."""
    latest = _latest_release()
    running = Version(PROJECT_VERSION)
    if not running.is_prerelease or Version(latest.version) > running:
        return latest
    try:
        return _next_candidate(running) or latest
    except (OSError, HTTPException, ValueError) as error:
        _LOGGER.warning("Unable to look for a candidate: %s", error_for_log(error))
        return latest


def _latest_release() -> Release:
    # An answer that is too large is cut, and then it is no JSON.
    answer = download_from_github(update_source().latest)
    return _GitHubsRelease.model_validate_json(answer).read()


def _next_candidate(running: Version) -> Release | None:
    """The newest candidate of the version that the running one is a candidate of, if it
    is newer and has a signed list."""
    own = re.compile(rf"v{re.escape(running.base_version)}rc[1-9][0-9]{{0,4}}")
    newest: _ListedRelease | None = None
    newest_version = running
    for each in _RELEASES.validate_json(download_from_github(update_source().releases)):
        if each.draft or not own.fullmatch(each.tag_name):
            continue
        version = each.tag_name.removeprefix("v")
        has_list = any(file.name == list_name(version) for file in each.assets)
        if has_list and Version(version) > newest_version:
            newest, newest_version = each, Version(version)
    return None if newest is None else newest.read()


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


def _check_list(version: str) -> _CheckedList:
    try:
        return _CheckedList(version, signed_package(version), None)
    except LedFxError as error:
        return _CheckedList(version, None, error.told)
    except Exception:
        _LOGGER.exception("The check of the update to %s failed", VersionText(version))
        return _CheckedList(version, None, NOT_DOWNLOADED(version=version))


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
        self._checked_list: _CheckedList | None = None
        self._checking_list: threading.Thread | None = None
        self._checks_a_list = False
        # What came of the last update. The core reads it when it starts.
        self.last_install: LastInstall | None = None
        # The version that the job which installs an update is at.
        self.installing: str | None = None
        self._told = self._known()
        # _looks_by_itself, as of the last change of the setting.
        self._was_on = self._looks_by_itself
        self._turned_on = asyncio.Event()
        # The look that clients wait for.
        self._looking: tuple[_Look, asyncio.Future[UpdateCheck]] | None = None

    @property
    def _looks_by_itself(self) -> bool:
        """Whether the user said yes to it: no answer is a no. Never as an app of Home
        Assistant, which offers the update itself."""
        said_yes = self._ledfx.config.check_for_updates is True
        return said_yes and not is_home_assistant_app()

    def known(self) -> KnownUpdate:
        """What LedFx knows. It asks nobody."""
        with self._lock:
            return self._known()

    def _known(self) -> KnownUpdate:
        # What somebody's own look found shows without a yes too.
        has_looked = self._latest is not None or self._last_check_failed
        why_not = why_not_to_look(
            offline=self._ledfx.offline_mode,
            turned_on=has_looked or self._looks_by_itself,
        )
        if why_not is not None:
            return KnownUpdate(why_not, None, None, False)
        if self._latest is not None:
            status = _status_with(self._latest)
        else:
            status = "check_failed" if self._last_check_failed else "not_checked"
        package, no_package = None, NONE_KNOWN
        if status == "available" and self._latest is not None:
            package, no_package = self._package_of(self._latest.version)
        return KnownUpdate(
            status,
            self._latest,
            self._checked_at,
            self._last_check_failed,
            package,
            no_package,
        )

    def _package_of(self, version: str) -> tuple[SignedPackage | None, Told | None]:
        checked = self._checked_list
        if checked is None or checked.version != version:
            return None, BEING_CHECKED
        if checked.package is None and self._checks_a_list:
            return None, BEING_CHECKED  # again, so what came of the last time is old
        return checked.package, checked.refused

    def look(self, *, asked_by_user: bool = False) -> UpdateCheck:
        """Look now, and remember what came of it. Somebody who asks for it, as in the
        tray menu, gets an answer without a yes in check_for_updates too. Blocks:
        never on the loop. The signed list of a newer release is checked beside it."""
        return self._look(self._begin_look(asked_by_user))

    def _begin_look(self, asked_by_user: bool) -> _Look:
        with self._lock:
            self._looks_begun += 1
            return _Look(self._looks_begun, asked_by_user)

    def _is_wanted(self, look: _Look) -> bool:
        """Not if somebody turned it off while LedFx looked by itself."""
        return look.asked_by_user or self._looks_by_itself

    def _look(self, look: _Look) -> UpdateCheck:
        check = self._ask(look)
        if (
            check.status == "available"
            and check.latest is not None
            and self._is_wanted(look)
        ):
            self._check_list_of(check.latest.version)
        return check

    def _ask(self, look: _Look) -> UpdateCheck:
        offline = self._ledfx.offline_mode
        turned_on = self._is_wanted(look)
        if why_not_to_look(offline=offline, turned_on=turned_on) is None:
            fresh = self._fresh_answer()
            if fresh is not None:
                return fresh
        check = check_for_update(offline=offline, turned_on=turned_on)
        self._remember(look, check)
        return check

    async def look_for_client(
        self, *, asked_by_user: bool, longest: float | None = None
    ) -> UpdateCheck:
        """look, for a client, which has its answer within the longest time, or
        LONGEST_CHECK_SECONDS, and which LedFx's exit doesn't wait for longer. A
        client that may ask by itself, without a user (not asked_by_user), needs
        the yes in check_for_updates. Clients that ask at the same time share one
        look, but a person doesn't wait for one that nobody asked for: it ends without
        an answer when somebody turns it off. Loop only."""
        longest = LONGEST_CHECK_SECONDS if longest is None else longest
        assert_loop_thread(self._ledfx.loop)
        why_not = why_not_to_look(
            offline=self._ledfx.offline_mode,
            turned_on=asked_by_user or self._looks_by_itself,
        )
        if why_not is not None:
            return UpdateCheck(why_not, None)
        if (
            self._looking is None
            or self._looking[1].done()
            or (asked_by_user and not self._looking[0].asked_by_user)
        ):
            look = self._begin_look(asked_by_user)
            self._looking = (
                look,
                start_on_a_daemon_thread(
                    asyncio.get_running_loop(),
                    partial(self._look, look),
                    "Update check",
                ),
            )
        look, looking = self._looking
        try:
            async with asyncio.timeout(longest):
                return await asyncio.shield(looking)
        except TimeoutError:
            _LOGGER.warning("Unable to get update information: no answer in time")
            if self._looking is not None and self._looking[0] is look:
                self._looking = None  # the next client doesn't wait for this one
            failed = UpdateCheck("check_failed", None)
            self._remember(look, failed)
            return failed

    def why_not_to_install(self) -> Told | None:
        """Why this LedFx can't install any update itself. Blocks for files."""
        return why_not_to_install(
            installation_kind(),
            offline=self._ledfx.offline_mode,
            config_dir=self._ledfx.config_dir,
        )

    def _check_list_of(self, version: str) -> None:
        """Check the signed list of this version on a thread of its own, unless that
        is done, or this LedFx can't install the version anyway."""
        if self.why_not_to_install() is not None:
            return
        with self._lock:
            if self._package_of(version)[0] is not None:
                return
            if self._checks_a_list:
                return  # that thread takes this version next
            self._checks_a_list = True
            self._checking_list = threading.Thread(
                target=self._check_lists,
                args=(version,),
                name="Update list",
                daemon=True,  # LedFx's exit doesn't wait for it
            )
            self._checking_list.start()
        self._tell()

    def _check_lists(self, version: str) -> None:
        """Check the list of this version, and of one that came out meanwhile."""
        newest: str | None = version
        while newest is not None:
            checked = _check_list(newest)
            with self._lock:
                self._checked_list = checked
                newest = self._version_to_check()
                self._checks_a_list = newest is not None
            self._tell()

    def _version_to_check(self) -> str | None:
        """The version on offer, if nobody has checked its list. Under the lock."""
        if self._latest is None or _status_with(self._latest) != "available":
            return None
        version, checked = self._latest.version, self._checked_list
        return None if checked and checked.version == version else version

    async def package_to_install(self) -> SignedPackage:
        """What installs the newest release. LedFx looks anew first, as somebody can
        have called that release back. Raises Conflict when LedFx can't install one,
        and NotReady when GitHub doesn't answer. Loop only."""
        assert_loop_thread(self._ledfx.loop)
        why_not = await asyncio.to_thread(self.why_not_to_install)
        if why_not is not None:
            raise Conflict(why_not)
        with self._lock:
            self._fresh_until = 0.0  # what LedFx heard a moment ago isn't enough
        # As long as GitHub's answer may take: somebody waits for just this one.
        check = await self.look_for_client(asked_by_user=True, longest=LIST_SECONDS)
        if check.status == "check_failed":
            raise NotReady(_NO_ANSWER)
        checking = self._checking_list
        if checking is not None:
            # A little longer than the check itself, which has its own limit.
            wait = partial(checking.join, LIST_SECONDS + 1)
            await on_a_daemon_thread(wait, "Update list wait")
        known = self.known()
        if known.package is None:
            raise Conflict(known.no_package or BEING_CHECKED)
        return known.package

    async def look_every_day(self, look: Callable[[], object]) -> None:
        """Call look now, then about once a day, and when somebody turns
        check_for_updates on. After a look that failed, again within the hour.
        look runs on a thread of its own. Never ends by itself. Loop only."""
        while True:
            try:
                await on_a_daemon_thread(look, "Update check")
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
        was_on, self._was_on = self._was_on, self._looks_by_itself
        if was_on and not self._was_on:
            self._forget()
        self._tell()
        if self._was_on and not was_on:
            self._turned_on.set()

    def _fresh_answer(self) -> UpdateCheck | None:
        with self._lock:
            if self._latest is None or time.monotonic() >= self._fresh_until:
                return None
            return UpdateCheck(_status_with(self._latest), self._latest)

    def _remember(self, look: _Look, check: UpdateCheck) -> None:
        """Keep what this look found, if it is wanted still and no newer one has ended
        already. A client can give up a look that then has its answer after all."""
        has_answer = check.latest is not None
        # With the lock, so that _forget comes before all of this, or after it.
        with self._lock:
            is_newer = look.number > self._known_by_look
            is_late_answer = look.number == self._known_by_look and has_answer
            asked = has_answer or check.status == "check_failed"
            if asked and (is_newer or is_late_answer) and self._is_wanted(look):
                self._known_by_look = look.number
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

    def _forget(self) -> None:
        """Somebody turned the look off: LedFx offers no release any more, until they
        look for one themselves."""
        with self._lock:
            self._latest = self._checked_at = None
            self._last_check_failed = False
            self._fresh_until = 0.0

    def _tell(self) -> None:
        """Tell who follows it, if what LedFx knows has changed."""
        with self._lock:
            known = self._known()
            if known == self._told:
                return
            self._told = known
        self._ledfx.events.fire_event(ResourceChangedEvent(Resource.UPDATE, None))
