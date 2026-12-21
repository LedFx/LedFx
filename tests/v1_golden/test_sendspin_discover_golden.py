"""v1 goldens for GET /api/sendspin/discover. Recorded before the search moved
out of the handler; every later change must keep these bytes. Regenerate with:

    LEDFX_UPDATE_GOLDENS=1 uv run pytest tests/v1_golden -q
"""

from ipaddress import IPv4Address, IPv6Address

import pytest

from ledfx import mdns_manager
from ledfx.api import sendspin_discover
from ledfx.api.sendspin_discover import SendspinDiscoverEndpoint
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.fake_mdns import Advertised, FakeMdns
from tests.v1_golden.harness import (
    Step,
    build_app,
    check,
    golden_names,
    replay,
    updating,
)

DISCOVER = "/api/sendspin/discover"
SEARCH: Step = ("GET", f"{DISCOVER}?timeout=0.1", None)
SERVICE = "_sendspin-server._tcp.local."
KITCHEN = Advertised(
    f"Kitchen.{SERVICE}", "kitchen.local.", IPv4Address("192.0.2.7"), port=8927
)
SERVERS = (
    KITCHEN,
    # A name of its own, another port, and a path without its slash.
    Advertised(
        f"Eg-HpzjKb8In1EqfW_x.{SERVICE}",
        "music.local.",
        IPv4Address("192.0.2.8"),
        port=9000,
        properties={"name": "Music (2be6)", "path": "music"},
    ),
    # Its address records were lost, and it gives no port.
    Advertised(f"Porch.{SERVICE}", "porch.local."),
    Advertised(
        f"Attic.{SERVICE}",
        "attic.local.",
        IPv6Address("fe80::1"),
        IPv6Address("2001:db8::7"),
        port=8927,
    ),
    Advertised(
        f"Cellar.{SERVICE}", "cellar.local.", IPv4Address("169.254.0.9"), port=8927
    ),
    # It never says which host it is on.
    Advertised(f"Silent.{SERVICE}", None),
)

SCENARIOS: dict[str, tuple[tuple[Advertised, ...], list[Step]]] = {
    "found": (SERVERS, [SEARCH]),
    "none": ((), [SEARCH]),
    "refused_queries": (
        (),
        [
            ("GET", f"{DISCOVER}?timeout={timeout}", None)
            for timeout in ("abc", "", "0", "30.1", "nan")
        ],
    ),
    "unavailable": (SERVERS, [SEARCH]),
    "no_network": (SERVERS, [SEARCH]),
}


@pytest.mark.parametrize("name", sorted(SCENARIOS))
async def test_v1_sendspin_discover_is_unchanged(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    services, steps = SCENARIOS[name]
    mdns = FakeMdns(*services)
    mdns.install(monkeypatch, mdns_manager)
    if name == "no_network":

        def no_network() -> None:
            raise OSError(101, "Network is unreachable")

        monkeypatch.setattr(mdns_manager, "AsyncZeroconf", no_network)
    monkeypatch.setattr(
        sendspin_discover, "_sendspin_available", lambda: name != "unavailable"
    )
    kitchen = {"server_url": "ws://192.0.2.7:8927/sendspin"}
    ledfx = fake_ledfx({"sendspin_servers": {"kitchen": kitchen}})

    records = await replay(build_app(ledfx, (SendspinDiscoverEndpoint,)), steps)

    check("sendspin_discover", name, records)
    assert (mdns.open_browsers, mdns.open_zeroconfs) == (0, 0)


def test_every_golden_has_a_scenario() -> None:
    if not updating():
        assert golden_names("sendspin_discover") == set(SCENARIOS)
