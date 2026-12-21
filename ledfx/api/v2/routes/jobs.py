"""v2 jobs: how work that a request started is getting on."""

from ledfx.api.v2.core.jobs import JobsDep
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.ids import JobIdParam
from ledfx.api.v2.models.jobs import Job

router = Router(tag="jobs")


@router.get("/jobs/{job_id}")
async def get_job(job_id: JobIdParam, jobs: JobsDep) -> Job:
    """Get a job.

    Ask again until its status is no longer running. The last 100 jobs that
    finished are kept, until LedFx stops; an older one is a 404.
    """
    return jobs.get_or_raise(job_id)
