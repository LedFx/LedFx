"""v2 discovery: search for devices, Sendspin servers, MQTT brokers and Music
Assistant, and add none."""

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.jobs import GrowingList, JobsDep
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.jobs import Job
from ledfx.errors import Unavailable
from ledfx.launchpad_discovery import FoundLaunchpad, find_launchpad
from ledfx.lifx_discovery import FoundLIFX, find_lifx_devices
from ledfx.mqtt_discovery import (
    MQTT_SEARCH_S,
    FoundBroker,
    FoundHomeAssistant,
    find_mqtt,
)
from ledfx.music_assistant_discovery import (
    MUSIC_ASSISTANT_SEARCH_S,
    FoundMusicAssistant,
    find_music_assistant,
)
from ledfx.sendspin import ensure_sendspin_available
from ledfx.sendspin.discovery import (
    SENDSPIN_SEARCH_S,
    FoundSendspinServer,
    find_sendspin_servers,
)
from ledfx.wled_discovery import FoundWLED

router = Router(tag="discovery")


@router.post("/discovery/wled", status=202)
async def discover_wleds(ledfx: LedFxDep, jobs: JobsDep) -> Job:
    """Search the network for WLEDs.

    Answers at once with a job, which runs for about 5 seconds, and for 14 at
    most when a WLED is slow to answer; read it with GET /jobs/{job_id}. Its
    result grows as WLEDs answer. The search adds no device: to add one, create
    a device with its type and config. The config has its IP address. It has
    its host name instead when that doesn't end in .local and a name server knows
    it, or when the WLED gave no address. device_id names the device LedFx already
    had there when it was found, or is null. While a search runs, another request
    gets the same job.
    """
    found = GrowingList[FoundWLED]()
    return jobs.running("discover-wled") or jobs.start(
        "discover-wled",
        ledfx.wled_discovery.find_wleds(found),
        result=found,
        can_cancel=True,
    )


@router.post("/discovery/lifx", status=202)
async def discover_lifx(ledfx: LedFxDep, jobs: JobsDep) -> Job:
    """Search the network for LIFX devices.

    Answers at once with a job, which runs for about 5 seconds, and for 10 at
    most when a device is slow to answer; read it with GET /jobs/{job_id}. It searches
    by broadcast (to the setting lifx_broadcast_address) and by mDNS. Its
    result grows as devices answer. The search adds no device: to add one,
    create a device with its type and config. device_id names the device that
    LedFx already had for it when it was found, also when that one still has
    an old address, or is null. While a search runs, another request gets the
    same job.
    """
    found = GrowingList[FoundLIFX]()
    return jobs.running("discover-lifx") or jobs.start(
        "discover-lifx",
        find_lifx_devices(ledfx, found),
        result=found,
        can_cancel=True,
    )


@router.post("/discovery/launchpad", status=202)
async def discover_launchpad(ledfx: LedFxDep, jobs: JobsDep) -> Job:
    """Look for a Launchpad attached to LedFx's machine.

    Answers at once with a job, which usually ends within a second and can't be
    cancelled; read it with GET /jobs/{job_id}. Its result has one Launchpad at
    most, the one that a Launchpad device uses, and none if LedFx can't drive
    that model. It adds no device: to add it, create a device with its type and
    config, and with create_segments for a virtual per group of pads (one of the
    settings that the device schema lists in ask_when_adding). device_id
    names the Launchpad device that LedFx already had, or is null. While a
    search runs, another request gets the same job.
    """
    found = GrowingList[FoundLaunchpad]()
    return jobs.running("discover-launchpad") or jobs.start(
        "discover-launchpad", find_launchpad(ledfx, found), result=found
    )


@router.post("/discovery/sendspin", status=202, errors=[Unavailable])
async def discover_sendspin_servers(ledfx: LedFxDep, jobs: JobsDep) -> Job:
    """Search the network for Sendspin servers.

    Answers at once with a job, which runs for about 3 seconds, and for 6 at
    most when a server is slow to answer; read it with GET /jobs/{job_id}. Its
    result grows as servers answer. The search adds none: to add one, send its
    name and server_url to POST /sendspin-servers. server_id names the server
    that LedFx already had with that server_url when it was found, also when
    LedFx keeps a login or a token in it, or is null.
    While a search runs, another request gets the same job. Answers 503 when
    this LedFx can't use Sendspin.
    """
    ensure_sendspin_available()
    found = GrowingList[FoundSendspinServer]()
    return jobs.running("discover-sendspin") or jobs.start(
        "discover-sendspin",
        find_sendspin_servers(
            ledfx.mdns, ledfx.sendspin_servers, found, SENDSPIN_SEARCH_S
        ),
        result=found,
        can_cancel=True,
    )


@router.post("/discovery/mqtt", status=202)
async def discover_mqtt(ledfx: LedFxDep, jobs: JobsDep) -> Job:
    """Search the network for MQTT brokers and Home Assistant.

    Answers at once with a job, which runs for about 3 seconds, and for 6 at
    most when one is slow to answer; read it with GET /jobs/{job_id}. Its result
    grows as they answer; found says which of the two each one is. The search
    adds nothing. To connect to a broker, create an integration of type mqtt or
    mqtt_hass with its address as ip_address, and its port; one of type mqtt
    needs a topic too. One at port 8883 usually needs tls as well, and as its
    ip_address the name in its certificate. Home Assistant does not say which
    broker it uses: that is often one on the same address, at port 1883. Many
    brokers don't announce themselves, so an empty result does not mean that
    there is none. While a search runs, another request gets the same job.
    """
    found = GrowingList[FoundBroker | FoundHomeAssistant]()
    return jobs.running("discover-mqtt") or jobs.start(
        "discover-mqtt",
        find_mqtt(ledfx.mdns, found, MQTT_SEARCH_S),
        result=found,
        can_cancel=True,
    )


@router.post("/discovery/music-assistant", status=202)
async def discover_music_assistant(ledfx: LedFxDep, jobs: JobsDep) -> Job:
    """Search the network for Music Assistant servers.

    Answers at once with a job, which runs for about 3 seconds, and for 6 at
    most when a server is slow to answer; read it with GET /jobs/{job_id}. Its
    result grows as servers answer. The search adds nothing: to use one, create
    an integration of type music_assistant with its address as ip_address, its
    port, and an access token that a person makes in Music Assistant. While a
    search runs, another request gets the same job.
    """
    found = GrowingList[FoundMusicAssistant]()
    return jobs.running("discover-music-assistant") or jobs.start(
        "discover-music-assistant",
        find_music_assistant(ledfx.mdns, found, MUSIC_ASSISTANT_SEARCH_S),
        result=found,
        can_cancel=True,
    )
