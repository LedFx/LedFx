"""Pairing: a Hue bridge or a Nanoleaf lets LedFx in after somebody has pressed its
button. LedFx asks again and again until then, for a while."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import TYPE_CHECKING, Literal, TypeVar

import aiohttp

from ledfx.devices import OddReply
from ledfx.devices.nanoleaf import new_token
from ledfx.errors import NeedsPairing, NotReady
from ledfx.hubs import ensure_not_restarting
from ledfx.hue_bridge import HubTrouble, identity_at, looked_up, new_login
from ledfx.trouble import TroubleCode

if TYPE_CHECKING:
    from ledfx.configuration.models import HubEntry, HubLogin
    from ledfx.core import LedFxCore
    from ledfx.devices import Device

T = TypeVar("T")

# How long LedFx waits for somebody to press the button.
SECONDS_TO_PRESS = 60.0
# A bridge pairs for 30 seconds after its button was pressed.
SECONDS_BETWEEN_TRIES = 1.0

PRESS_ON_HUE = "Press the round button on top of the Hue bridge"
PRESS_ON_NANOLEAF = (
    "Hold the Nanoleaf's power button for 5 to 7 seconds, until its lights flash. For"
    " a Skylight, choose Connect to API in the settings of the device in the Nanoleaf"
    " app"
)


@dataclass(frozen=True)
class WaitingFor:
    """What somebody has to do before the work goes on."""

    waiting_for: Literal["button"]
    # One sentence for people, or two.
    what_to_do: str


@dataclass(frozen=True)
class Paired:
    """What LedFx paired with: a hub, or a device that has no hub."""

    hub_id: str | None = None
    device_id: str | None = None


Tell = Callable[[WaitingFor], None]


async def pair_hue(
    ledfx: "LedFxCore",
    address: str,
    port: int,
    tell: Tell,
    *,
    name: str | None = None,
    hub: "HubEntry | None" = None,
) -> Paired:
    """Pair with the Hue bridge at address: the login is for that bridge alone, and
    for every device behind it. hub: for this one, whichever bridge it had. Else
    for the hub that LedFx has for the bridge, or a new one. Raises NeedsPairing when
    nobody presses the button, and NotReady."""
    try:
        found = await looked_up(address)
        bridge = await identity_at(found, port)

        async def ask() -> "HubLogin | None":
            return await new_login(found, port, certificate=bridge.certificate)

        login = await _once_pressed(ask, PRESS_ON_HUE, tell)
    except HubTrouble as trouble:
        raise NotReady(_told(trouble, address, "Hue bridge")) from trouble
    paired = ledfx.hubs.paired(bridge, login, address, port, name=name, hub=hub)
    return Paired(hub_id=paired.id)


async def pair_nanoleaf(
    ledfx: "LedFxCore", address: str, port: int, tell: Tell, *, name: str | None = None
) -> Paired:
    """Pair with the Nanoleaf at address, and add it, or give the device that LedFx
    has for it the new token. Raises NeedsPairing when nobody presses the button, and
    what adding a device raises."""
    try:
        found = await looked_up(address)

        async def ask() -> str | None:
            return await new_token(found, port)

        token = await _once_pressed(ask, PRESS_ON_NANOLEAF, tell)
    except HubTrouble as trouble:
        raise NotReady(_told(trouble, address, "Nanoleaf")) from trouble
    except OddReply as error:
        raise NotReady(f"There is no Nanoleaf at {address}") from error
    except (OSError, TimeoutError, aiohttp.ClientError) as error:
        raise NotReady(f"Nothing answers at {address}") from error
    ensure_not_restarting(ledfx)
    known = _nanoleaf_at(ledfx, found, port)
    if known is not None:
        ledfx.devices.update_device_config(known, {"auth_token": token})
        return Paired(device_id=known.id)
    config: dict[str, object] = {
        "ip_address": address,
        "port": port,
        "auth_token": token,
        "name": ledfx.devices.first_free_name(name or "Nanoleaf"),
    }
    device = await ledfx.devices.add("nanoleaf", config)
    return Paired(device_id=device.id)


async def _once_pressed(
    ask: Callable[[], Awaitable[T | None]], what_to_do: str, tell: Tell
) -> T:
    """What ask answers once somebody has pressed the button. Any trouble ends the
    wait."""
    loop = asyncio.get_running_loop()
    give_up_at = loop.time() + SECONDS_TO_PRESS
    while (answer := await ask()) is None:
        if loop.time() >= give_up_at:
            raise NeedsPairing(f"Nobody did it in time. {what_to_do}, then try again")
        tell(WaitingFor("button", what_to_do))
        await asyncio.sleep(SECONDS_BETWEEN_TRIES)
    return answer


def _nanoleaf_at(ledfx: "LedFxCore", address: str, port: int) -> "Device | None":
    for device in ledfx.devices.values():
        if (
            device.type == "nanoleaf"
            and device.config.as_dict()["port"] == port
            and IPv4Address(address) in ledfx.devices.destinations_of(device)
        ):
            return device
    return None


def _told(trouble: HubTrouble, address: str, what: str) -> str:
    """A hub's trouble says "its address", but this one may be nowhere yet."""
    match trouble.code:
        case TroubleCode.NO_ANSWER:
            return f"Nothing answers at {address}"
        case TroubleCode.UNKNOWN_HOST:
            return f"{address} was not found in the network"
        case TroubleCode.NOT_THIS_SERVICE:
            return f"There is no {what} at {address}"
        case _:
            return f"The {what} at {address} answered, but did not pair with LedFx"
