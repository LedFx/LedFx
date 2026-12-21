"""v2 discovery: search for devices, and add none of them."""

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.jobs import JobsDep
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.discovery import OpenRGBServer
from ledfx.api.v2.models.jobs import Job
from ledfx.launchpad_discovery import FoundLaunchpad, find_launchpad
from ledfx.lifx_discovery import FoundLIFX, find_lifx_devices
from ledfx.mdns_manager import FoundWLED
from ledfx.openrgb_discovery import FoundOpenRGB, find_openrgb_devices

router = Router(tag="discovery")


@router.post("/discovery/wled", status=202)
async def discover_wleds(ledfx: LedFxDep, jobs: JobsDep) -> Job:
    """Search the network for WLEDs.

    Answers at once with a job, which runs for about 5 seconds, and for 14 at
    most when a WLED is slow to answer; read it with GET /jobs/{job_id}. Its
    result grows as WLEDs answer. The search adds no device: to add one, create
    a device with its type and config. The config has its host name, so a new IP
    address does not lose it, or its IP address where LedFx cannot resolve that
    name, as in a container. device_id names the device LedFx already had there
    when it was found, or is null. While a search runs, another request gets the
    same job.
    """
    found: list[FoundWLED] = []
    return jobs.running("discover-wled") or jobs.start(
        "discover-wled", ledfx.zeroconf.find_wleds(found), result=found
    )


@router.post("/discovery/lifx", status=202)
async def discover_lifx(ledfx: LedFxDep, jobs: JobsDep) -> Job:
    """Search the network for LIFX devices.

    Answers at once with a job, which runs for as long as the setting
    lifx_discovery_timeout says; read it with GET /jobs/{job_id}. It searches
    by broadcast (to the setting lifx_broadcast_address) and by mDNS. Its
    result grows as devices answer. The search adds no device: to add one,
    create a device with its type and config. device_id names the device that
    LedFx already had for it when it was found, also when that one still has
    an old address, or is null. While a search runs, another request gets the
    same job.
    """
    found: list[FoundLIFX] = []
    return jobs.running("discover-lifx") or jobs.start(
        "discover-lifx", find_lifx_devices(ledfx, found), result=found
    )


@router.post("/discovery/launchpad", status=202)
async def discover_launchpad(ledfx: LedFxDep, jobs: JobsDep) -> Job:
    """Look for a Launchpad attached to LedFx's machine.

    Answers at once with a job, which usually ends within a second; read it
    with GET /jobs/{job_id}. Its result has one Launchpad at most, the one that
    a Launchpad device uses, and none if LedFx can't drive that model. It adds
    no device: to add it, create a device with its type and config, and with
    create_segments for a virtual per group of pads. device_id names the
    Launchpad device that LedFx already had, or is null. While a search runs,
    another request gets the same job.
    """
    found: list[FoundLaunchpad] = []
    return jobs.running("discover-launchpad") or jobs.start(
        "discover-launchpad", find_launchpad(ledfx, found), result=found
    )


@router.post("/discovery/openrgb", status=202)
async def discover_openrgb(body: OpenRGBServer, ledfx: LedFxDep, jobs: JobsDep) -> Job:
    """List the devices of an OpenRGB server.

    Answers at once with a job, which usually ends within a second, and within
    about 20 seconds in any case; read it with GET /jobs/{job_id}. Send {} for
    the server on LedFx's own machine. Devices without LEDs are left out. It
    adds no device: to add one, create a device with its type and config.
    device_id names the device that LedFx already had for it when it was found,
    or is null. Each request gets a job of its own, as it can name another
    server.
    """
    found: list[FoundOpenRGB] = []
    return jobs.start(
        "discover-openrgb",
        find_openrgb_devices(ledfx, body.ip_address, body.port, found),
        result=found,
    )
