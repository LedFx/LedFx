"""v2 jobs: how work that a request started is getting on."""

from ledfx.api.v2.core.jobs import JobsDep
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.ids import JobIdParam
from ledfx.api.v2.models.jobs import Job
from ledfx.errors import Conflict

router = Router(tag="jobs")


@router.get("/jobs/{job_id}")
async def get_job(job_id: JobIdParam, jobs: JobsDep) -> Job:
    """Get a job.

    Its status is running until it has ended. To follow it, ask again, or
    subscribe to the changes of job over the websocket. The last 100 jobs that
    finished are kept, until LedFx stops; an older one is a 404.
    """
    return jobs.get_or_raise(job_id)


@router.post("/jobs/{job_id}/cancel", errors=[Conflict])
async def cancel_job(job_id: JobIdParam, jobs: JobsDep) -> Job:
    """Cancel a job, such as a search that has found what you want.

    Answers once it has ended, within about a second: with the status cancelled,
    and what it had found until then. A job that has already finished stays as it
    is, and is answered. The job ends for every client that waits for it.
    Answers 409 for a running job whose can_cancel is false.
    """
    return await jobs.cancel(job_id)
