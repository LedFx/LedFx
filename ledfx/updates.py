"""The check for a newer LedFx release."""

import datetime
import logging
import os
from datetime import UTC
from typing import Literal, NamedTuple

import requests

from ledfx.consts import PROJECT_VERSION

_LOGGER = logging.getLogger(__name__)

_LATEST_RELEASE = "https://api.github.com/repos/LedFx/LedFx/releases/latest"

UpdateStatus = Literal[
    "offline", "turned_off", "not_a_release", "check_failed", "up_to_date", "available"
]


class Release(NamedTuple):
    version: str
    age_days: int
    url: str


class UpdateCheck(NamedTuple):
    status: UpdateStatus
    # The latest release, or None when LedFx didn't ask or got no answer.
    latest: Release | None


def is_release() -> bool:
    """Whether this LedFx was built as a release: its build sets IS_RELEASE."""
    return os.getenv("IS_RELEASE", "false").lower() != "false"


def check_for_update(*, offline: bool, turned_on: bool) -> UpdateCheck:
    """Ask GitHub for the latest release, unless LedFx runs with --offline, is
    not a release, or the setting check_for_updates is not turned_on. Blocks for
    up to half a second: never on the loop."""
    if offline:
        _LOGGER.info("Not checking for updates: LedFx runs with --offline.")
        return UpdateCheck("offline", None)
    if not turned_on:
        _LOGGER.info("Not checking for updates: it is turned off in the settings.")
        return UpdateCheck("turned_off", None)
    if not is_release():
        _LOGGER.info("Not checking for updates - not a release.")
        return UpdateCheck("not_a_release", None)
    _LOGGER.info("Checking for updates...")
    try:
        latest = _latest_release()
    except requests.RequestException as error:
        _LOGGER.warning("Unable to get update information: %s", error)
        return UpdateCheck("check_failed", None)
    if latest.version == PROJECT_VERSION:
        _LOGGER.info("LedFx is up to date.")
        return UpdateCheck("up_to_date", latest)
    _LOGGER.warning(
        "New version of LedFx available: %s - %s", latest.version, latest.url
    )
    return UpdateCheck("available", latest)


def _latest_release() -> Release:
    response = requests.get(_LATEST_RELEASE, timeout=0.5)
    response.raise_for_status()
    release = response.json()
    published = datetime.datetime.strptime(
        release["published_at"], "%Y-%m-%dT%H:%M:%SZ"
    ).replace(tzinfo=UTC)
    return Release(
        version=release["tag_name"].replace("v", ""),
        age_days=(datetime.datetime.now(UTC) - published).days,
        url=release["html_url"],
    )
