"""v2 OSC control: which messages come, and what they did."""

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.ids import IntegrationIdParam
from ledfx.api.v2.models.osc_control import LiveOsc
from ledfx.integrations.osc_control import OSCControl

router = Router(tag="integrations")


@router.get("/integrations/{integration_id}/osc")
async def get_live_osc(integration_id: IntegrationIdParam, ledfx: LedFxDep) -> LiveOsc:
    """Read which OSC messages come, and what they did.

    It changes many times a second: to follow it, send subscribe_osc over the
    websocket.
    """
    osc = ledfx.integrations.loaded_of_type(integration_id, OSCControl)
    return LiveOsc.of(osc.live())
