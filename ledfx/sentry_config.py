import logging
import os
from typing import TYPE_CHECKING

from ledfx.consts import PROJECT_VERSION
from ledfx.utilities.security_utils import without_url_secrets
from ledfx.utils import currently_frozen

if TYPE_CHECKING:
    from sentry_sdk.types import Breadcrumb, BreadcrumbHint, Event, Hint

_LOGGER = logging.getLogger(__name__)


def clean_breadcrumb(
    crumb: "Breadcrumb", hint: "BreadcrumbHint"
) -> "Breadcrumb | None":
    """Leave the HTTP requests LedFx made out of a crash report, as a Nanoleaf
    and a Hue bridge take their key in the path, and what could be secret in a
    URL out of its log lines."""
    if crumb.get("category") == "httplib":
        return None
    # What a library adds to a log record, for its own use.
    crumb.pop("data", None)
    if message := crumb.get("message"):
        crumb["message"] = without_url_secrets(message)
    return crumb


def clean_event(event: "Event", hint: "Hint") -> "Event":
    """Leave what could be secret in a URL out of the message and the errors of
    a crash report. Its breadcrumbs come from clean_breadcrumb.

    Of the request that was answered only the method and URL stay: its query and
    headers can hold an image's address with a login."""
    event.pop("extra", None)
    if request := event.get("request"):
        event["request"] = {
            part: without_url_secrets(str(request[part]))
            for part in ("method", "url")
            if part in request
        }
    if message := event.get("message"):
        event["message"] = without_url_secrets(message)
    if logged := event.get("logentry"):
        # Without its arguments: its formatted text has them, in their place.
        event["logentry"] = {
            part: without_url_secrets(text)
            for part, text in logged.items()
            if isinstance(text, str)
        }
    for error in event.get("exception", {}).get("values", []):
        if value := error.get("value"):
            error["value"] = without_url_secrets(value)
    return event


def setup_sentry():
    """
    Set up the Sentry configuration based on the environment variables.
    If running in development mode, a development Sentry DSN is used along with a sample rate of 0.
    If running in production mode, a production Sentry DSN is used along with a sample rate of 0.
    The release version is determined based on the project version and the git commit hash.
    """

    # import is done here to avoid attempting to import sentry_sdk when in offline mode
    import sentry_sdk
    from sentry_sdk.integrations.aiohttp import AioHttpIntegration

    is_release = os.getenv("IS_RELEASE", "false").lower()

    if is_release == "false":
        _LOGGER.debug("Running in development mode.")
        sentry_dsn = "https://b192934eebd517c86bf7e9c512b3888a@o482797.ingest.sentry.io/4506350241841152"
        # Change sample_rate to 1 to look at http calls, so all rest traffic stats
        sample_rate = 0

        try:
            if currently_frozen():
                commit_hash = os.getenv("GITHUB_SHA", "unknown")
            else:
                from subprocess import PIPE, Popen

                process = Popen(["git", "rev-parse", "HEAD"], stdout=PIPE)
                commit_hash, _ = process.communicate()
                commit_hash = commit_hash[:7].decode("utf-8")
                process.wait()
            # TODO: trap explicit exceptions if it becomes clear what they are
        except Exception as e:  # noqa: BLE001
            commit_hash = "unknown"
            _LOGGER.warning("Failed to get git commit hash: %s", e)
        finally:
            commit_hash = commit_hash[:7]
            release = f"ledfx@{PROJECT_VERSION}-{commit_hash}"
    else:
        _LOGGER.debug("Running in production mode.")
        # production / release behaviour due to injection of "prod" or anything really into ENVIRONMENT env variable
        sentry_dsn = "https://dc6070345a8dfa1f2f24433d16f7a133@o482797.ingest.sentry.io/4506350233321472"
        sample_rate = 0
        release = f"ledfx@{PROJECT_VERSION}"

    _LOGGER.info("Sentry Configuration:")
    _LOGGER.info("DSN (first ten): %s", sentry_dsn[8:18])
    _LOGGER.info("Sample rate: %s", sample_rate)
    _LOGGER.info("LedFx release: %s", release)

    sentry_sdk.init(
        sentry_dsn,
        traces_sample_rate=sample_rate,
        integrations=[AioHttpIntegration()],
        release=release,
        # A peer dropping its socket (a browser tab reloading, a script
        # exiting mid-request) is expected; Windows reports it as these.
        # Applies to captured exceptions and to error logs with exc_info.
        ignore_errors=[ConnectionResetError, ConnectionAbortedError],
        # A report carries the last log lines, at INFO and up, so a password or
        # token must stay out of the log too (Secret in configuration/fields.py).
        # These are the other ways one could get into a report.
        include_local_variables=False,
        max_request_body_size="never",
        before_breadcrumb=clean_breadcrumb,
        before_send=clean_event,
    )
