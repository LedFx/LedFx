"""v2 discovery: search for devices, and add none of them."""

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.jobs import JobsDep
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.jobs import Job
from ledfx.mdns_manager import FoundWLED

router = Router(tag="discovery")


@router.post("/discovery/wled", status=202)
async def discover_wleds(ledfx: LedFxDep, jobs: JobsDep) -> Job:
    """Search the network for WLEDs.

    Answers at once with a job, which runs for about 5 seconds, and for 14 at
    most when a WLED is slow to answer; read it with GET /jobs/{job_id}. Its
    result grows as WLEDs answer. The search adds no device: to add one, create
    a device with its type and config. The config has its host name, so a new IP
    address does not lose it; address is its IP address, for where host names
    ending in .local do not resolve. device_id names the device LedFx already
    had there when it was found, or is null. While a search runs, another
    request gets the same job.
    """
    found: list[FoundWLED] = []
    return jobs.running("discover-wled") or jobs.start(
        "discover-wled", ledfx.zeroconf.find_wleds(found), result=found
    )
