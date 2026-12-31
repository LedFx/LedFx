"""v2 pairing: with what lets LedFx in only after somebody pressed its button."""

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.jobs import Jobs, JobsDep, Progress
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.ids import HubIdParam
from ledfx.api.v2.models.jobs import Job
from ledfx.api.v2.models.pairing import HuePairing, PairingCreate
from ledfx.configuration.hubs import HUE_BRIDGE_PORT
from ledfx.configuration.models import HubEntry
from ledfx.core import LedFxCore
from ledfx.errors import Conflict, ensure_writable
from ledfx.messages import Message
from ledfx.pairing import pair_hue, pair_nanoleaf

router = Router(tag="pairing")


@router.post("/pairing", status=202)
async def start_pairing(body: PairingCreate, ledfx: LedFxDep, jobs: JobsDep) -> Job:
    """Pair with a Hue bridge or a Nanoleaf.

    Answers at once with a job; read it with GET /jobs/{job_id}. While its progress
    has what_to_do, show that to people: LedFx waits a minute for the button.
    Then result has the hub_id of the bridge, or the device_id of the Nanoleaf,
    which the job adds. One that LedFx had keeps its id, and all of its devices
    get the new login. No answer has the login. A job that failed says why in
    problem: of the type needs-pairing when nobody pressed the button. While a
    job runs, another request for the same type, address and port gets that one.
    """
    ensure_writable(ledfx)
    if isinstance(body, HuePairing):
        return _pair_hue(ledfx, jobs, body.address, HUE_BRIDGE_PORT, body.name, None)
    target = f"nanoleaf {body.address}:{body.port}"
    progress = Progress()
    return jobs.running("pair", target) or jobs.start(
        "pair",
        pair_nanoleaf(ledfx, body.address, body.port, progress.tell, name=body.name),
        target=target,
        can_cancel=True,
        progress=progress,
    )


@router.post("/hubs/{hub_id}/pairing", status=202, errors=[Conflict])
async def pair_hub_again(hub_id: HubIdParam, ledfx: LedFxDep, jobs: JobsDep) -> Job:
    """Pair with the bridge at a hub's address again.

    For a hub whose needs_pairing is true: the bridge forgot LedFx, or another
    one has taken its place. All devices behind it get the new login. The job is
    as for POST /pairing. An OpenRGB server needs no pairing: that is a 409.
    """
    ensure_writable(ledfx)
    hub = ledfx.hubs.get_or_raise(hub_id)
    if hub.type != "hue":
        raise Conflict(
            Message(
                "hub_without_pairing", '"{name}" doesn\'t need pairing.', name=hub.name
            )
        )
    return _pair_hue(ledfx, jobs, hub.address, hub.port, None, hub)


def _pair_hue(
    ledfx: LedFxCore,
    jobs: Jobs,
    address: str,
    port: int,
    name: str | None,
    hub: HubEntry | None,
) -> Job:
    target = f"hue {address}:{port} {None if hub is None else hub.id}"
    progress = Progress()
    return jobs.running("pair", target) or jobs.start(
        "pair",
        pair_hue(ledfx, address, port, progress.tell, name=name, hub=hub),
        target=target,
        can_cancel=True,
        progress=progress,
    )
