"""The jobs that v2 routes started: running, or finished lately."""

import asyncio
from collections.abc import Callable, Coroutine
from functools import partial
from typing import Annotated, TypeVar
from uuid import uuid4

from aiohttp import web
from typing_extensions import override

from ledfx.api.v2.core.binding import Depends
from ledfx.api.v2.core.problem import logged_problem
from ledfx.api.v2.models.jobs import Found, Job, JobKind
from ledfx.api.v2.models.jobs import WaitingFor as ShownStep
from ledfx.configuration.fields import JobId
from ledfx.errors import Conflict, NotFound
from ledfx.events import Events, Resource, ResourceChange, ResourceChangedEvent
from ledfx.integrations import Integration
from ledfx.messages import Message
from ledfx.pairing import Paired, WaitingFor
from ledfx.self_update import InstallStep, StartedInstall
from ledfx.wled_audio_reactive import WledSetUp

T = TypeVar("T")

# What work returns: the result of a job that finds no list of things.
Outcome = Paired | WledSetUp | StartedInstall | None

# How many finished jobs can still be read. The oldest is forgotten first.
FINISHED_JOBS_KEPT = 100


class GrowingList(list[T]):
    """What a search has found so far. It says when something is appended."""

    on_growth: Callable[[], None] | None = None

    @override
    def append(self, item: T) -> None:
        super().append(item)
        if self.on_growth is not None:
            self.on_growth()


class Progress:
    """What somebody has to do before a job goes on, or how far it is. It says when
    that changes."""

    def __init__(self) -> None:
        self._now: WaitingFor | InstallStep | None = None
        self.on_change: Callable[[WaitingFor | InstallStep], None] | None = None

    def tell(self, step: WaitingFor | InstallStep) -> None:
        if step != self._now:
            self._now = step
            if self.on_change is not None:
                self.on_change(step)


class Jobs:
    """Runs jobs and remembers them, in memory only. Loop only. Tells events
    when one starts, finds something, ends or is forgotten.

    The number of running jobs has no limit of its own: a route whose work is
    not worth doing twice at once hands out the job already running()."""

    def __init__(self, events: Events | None = None) -> None:
        self._events = events
        self._jobs: dict[JobId, Job] = {}  # the finished ones in finishing order
        # Of the running ones.
        self._tasks: dict[JobId, asyncio.Task[Outcome]] = {}
        self._targets: dict[JobId, str | None] = {}
        # What else names a job, of the running ones.
        self._named_by: dict[JobId, Resource | None] = {}
        self._askers: dict[JobId, Integration | None] = {}  # of the running ones
        self._cancelled: set[JobId] = set()  # of the running ones: they clean up

    def start(
        self,
        kind: JobKind,
        work: Coroutine[object, object, Outcome],
        result: Found | None = None,
        target: str | None = None,
        can_cancel: bool = False,
        progress: Progress | None = None,
        asked_by: Integration | None = None,
        named_by: Resource | None = None,
    ) -> Job:
        """Run work as a job. result is the list that work appends to, and a
        GrowingList for a notice each time; what work returns is the result of one
        without a list. progress is what work tells its steps. target says what it
        works on, for a kind that can run on several at once, and asked_by whose work
        it is (was_asked_by). named_by is a resource whose answer has the id of the job
        while it runs. can_cancel: work, once cancelled, soon ends, and leaves
        nothing open or half done."""
        job = Job(
            JobId(str(uuid4())), kind, "running", can_cancel, result, problem=None
        )
        self._jobs[job.id] = job
        self._targets[job.id] = target
        self._askers[job.id] = asked_by
        self._named_by[job.id] = named_by
        self._tasks[job.id] = task = asyncio.create_task(work)
        task.add_done_callback(partial(self._finish, job))
        if isinstance(result, GrowingList):
            result.on_growth = partial(self._tell, job.id)
        if progress is not None:
            progress.on_change = partial(self._show_progress, job)
        self._tell(job.id)
        self._tell_who_names(job.id)
        return job

    def running(self, kind: JobKind, target: str | None = None) -> Job | None:
        """The job of this kind that is running on target, if there is one. Not
        one that is being cancelled: it will find nothing more."""
        for job_id in self._tasks:
            job = self._jobs[job_id]
            if job_id in self._cancelled:
                continue
            if job.kind == kind and self._targets[job_id] == target:
                return job
        return None

    def was_asked_by(self, job: Job, integration: Integration) -> bool:
        """Whether a running job is this integration's work, also before it has
        begun."""
        return self._askers.get(job.id) is integration

    def latest(self, kind: JobKind, target: str | None = None) -> Job | None:
        """The last job of this kind on target, running or finished. For a kind that
        runs on a target once at a time."""
        for job in reversed(self._jobs.values()):
            if job.kind == kind and self._targets[job.id] == target:
                return job
        return None

    def get_or_raise(self, job_id: JobId) -> Job:
        job = self._jobs.get(job_id)
        if job is None:
            raise NotFound("Job", job_id)
        return job

    async def wait_for_end(self, job_id: JobId) -> None:
        """Wait until this job is no longer running."""
        task = self._tasks.get(job_id)
        if task is not None:
            await asyncio.wait({task})

    async def cancel(self, job_id: JobId) -> Job:
        """Cancel a job, and wait until it has cleaned up. One that has finished
        stays as it is. Raises Conflict for a running one that can't be
        cancelled."""
        job = self.get_or_raise(job_id)
        task = self._tasks.get(job_id)
        if task is None:
            return job
        if not job.can_cancel:
            raise Conflict(
                Message(
                    "job_not_cancellable",
                    "This job can't be canceled. It finishes on its own.",
                )
            )
        self._cancel_once(job_id)
        await asyncio.wait([task])
        return job

    async def cancel_all(self) -> None:
        """Cancel the running jobs, whatever they are, and wait until each has
        cleaned up."""
        tasks = list(self._tasks.values())
        for job_id in self._tasks:
            self._cancel_once(job_id)
        await asyncio.gather(*tasks, return_exceptions=True)

    def _cancel_once(self, job_id: JobId) -> None:
        """A second time would cut the clean-up short."""
        if job_id not in self._cancelled:
            self._cancelled.add(job_id)
            self._tasks[job_id].cancel()

    def _show_progress(self, job: Job, step: WaitingFor | InstallStep) -> None:
        if isinstance(step, InstallStep):
            job.progress = step
            job.can_cancel = step.doing == "downloading"
        else:
            job.progress = ShownStep.of(step)
        self._tell(job.id)

    def _finish(self, job: Job, task: asyncio.Task[Outcome]) -> None:
        job.progress = None
        if task.cancelled():
            job.status = "cancelled"
        elif (error := task.exception()) is not None:
            job.status = "failed"
            job.problem = logged_problem(error, f"job {job.kind}")
        else:
            job.status = "succeeded"
            if (result := task.result()) is not None:
                job.result = result
        del self._tasks[job.id], self._askers[job.id]
        self._cancelled.discard(job.id)
        self._jobs[job.id] = self._jobs.pop(job.id)  # now the latest to finish
        self._tell(job.id)
        self._tell_who_names(job.id)
        del self._named_by[job.id]
        finished = [j.id for j in self._jobs.values() if j.status != "running"]
        for job_id in finished[:-FINISHED_JOBS_KEPT]:
            del self._jobs[job_id], self._targets[job_id]
            self._tell(job_id, "removed")

    def _tell_who_names(self, job_id: JobId) -> None:
        resource = self._named_by[job_id]
        if self._events is not None and resource is not None:
            self._events.fire_event(ResourceChangedEvent(resource, None))

    def _tell(self, job_id: JobId, change: ResourceChange = "changed") -> None:
        if self._events is not None:
            self._events.fire_event(ResourceChangedEvent(Resource.JOB, job_id, change))


JOBS_KEY: web.AppKey[Jobs] = web.AppKey("v2_jobs")


def _get_jobs(request: web.Request) -> Jobs:
    return request.app[JOBS_KEY]


JobsDep = Annotated[Jobs, Depends(_get_jobs)]


def add_jobs(app: web.Application, events: Events | None = None) -> None:
    """Give app its jobs; they end when it shuts down."""
    jobs = Jobs(events)
    app[JOBS_KEY] = jobs

    async def cancel_jobs(app: web.Application) -> None:
        await jobs.cancel_all()

    app.on_shutdown.append(cancel_jobs)
