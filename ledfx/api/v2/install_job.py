"""The job that installs an update: the API and the tray start the same one."""

from typing import TYPE_CHECKING

from ledfx.api.v2.core.jobs import Jobs, Progress
from ledfx.api.v2.models.jobs import Job
from ledfx.errors import Conflict, LedFxError
from ledfx.events import Resource
from ledfx.messages import Sentence
from ledfx.self_update import install_update

if TYPE_CHECKING:
    from ledfx.core import LedFxCore


_ANOTHER_NOW = Sentence(
    "update_is_another_now",
    "LedFx {version} is the newest version now. Choose the update again to install it.",
)


async def start_install(
    ledfx: "LedFxCore", jobs: Jobs, confirmed: str | None = None
) -> Job:
    """Start to install the newest release, or get the job that is at it. Raises Conflict
    when LedFx can't install one, or when it isn't the version that somebody confirmed,
    and NotReady when GitHub doesn't answer. Loop only."""

    def job_at_it() -> Job | None:
        job = current_install(jobs)
        if job is not None:
            _check_confirmed(ledfx.updates.installing, confirmed)
        return job

    job = job_at_it()
    if job is not None:
        return job
    try:
        package = await ledfx.updates.package_to_install()
    except LedFxError:
        # Somebody else may have asked for it meanwhile.
        job = job_at_it()
        if job is not None:
            return job
        raise
    job = job_at_it()
    if job is not None:
        return job
    _check_confirmed(package.version, confirmed)
    ledfx.updates.installing = package.version
    progress = Progress()
    return jobs.start(
        "install-update",
        install_update(ledfx, package, progress.tell),
        can_cancel=True,
        progress=progress,
        named_by=Resource.UPDATE,
    )


def _check_confirmed(version: str | None, confirmed: str | None) -> None:
    if version is not None and confirmed is not None and version != confirmed:
        raise Conflict(_ANOTHER_NOW(version=version))


def current_install(jobs: Jobs) -> Job | None:
    """The job that installs an update, until LedFx has ended for the new one."""
    running = jobs.running("install-update")
    if running is not None:
        return running
    last = jobs.latest("install-update")
    # LedFx ends in a moment, for the new one.
    if last is not None and last.status == "succeeded":
        return last
    return None
