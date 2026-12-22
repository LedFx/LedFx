"""v1 goldens for /api/sendspin/servers: list, add, change and remove.

Recorded before the handlers' logic moved into a manager; every later change
must keep these bytes, except where a commit re-records a golden on purpose
and says so. Regenerate with:

    LEDFX_UPDATE_GOLDENS=1 uv run pytest tests/v1_golden -q

Each golden ends with what the requests had LedFx do, in order: save, load
the servers into the audio system, and restart or close a server's stream.
"""

from unittest.mock import MagicMock

import pytest

from ledfx.api.sendspin_server import SendspinServerEndpoint
from ledfx.api.sendspin_servers import SendspinServersEndpoint
from tests.test_utilities.fake_ledfx import fake_ledfx
from tests.test_utilities.virtuals_core import enter_safe_mode
from tests.v1_golden.harness import (
    Raw,
    Step,
    build_app,
    check,
    golden_names,
    replay,
    updating,
)

SERVERS = "/api/sendspin/servers"
KITCHEN = f"{SERVERS}/kitchen"
GHOST = f"{SERVERS}/ghost"
URL = "ws://192.0.2.7:8927/sendspin"
LISTED: Step = ("GET", SERVERS, None)

CONFIG: dict[str, object] = {
    "sendspin_servers": {
        "kitchen": {"server_url": "ws://192.0.2.1:8927/sendspin"},
        "living-room": {
            "server_url": "wss://music.example:443/sendspin",
            "client_name": "Lights",
        },
    }
}

BAD_URLS: list[object] = [
    5,
    None,
    "",
    "http://192.0.2.7:8927/sendspin",
    "ws:///sendspin",
    "ws://192.0.2.7:99999/sendspin",
    "ws://192.0.2.7:8927/../sendspin",
    "ws://192.0.2.7:8927/\x00",
]


def add(name: object, url: object = URL, **more: object) -> Step:
    return ("POST", SERVERS, {"id": name, "server_url": url, **more})


SCENARIOS: dict[str, list[Step]] = {
    "add": [
        add("Bath Room!"),
        add("office", f"  {URL}  ", client_name="Desk"),
        # No letter or digit is left of these names.
        add(""),
        add("???"),
        add("extra", unknown_key=1),
        LISTED,
    ],
    "add_refused": [
        ("POST", SERVERS, {}),
        ("POST", SERVERS, {"server_url": URL}),
        ("POST", SERVERS, {"id": "office"}),
        add(5),
        add(None),
        add("kitchen"),
        add("Living Room"),
        *(add("office", url) for url in BAD_URLS),
        # The url is checked before the id is.
        add("kitchen", "http://192.0.2.7/"),
        add("office", client_name=5),
        add("office", client_name=None),
        ("POST", SERVERS, Raw("{not json")),
        LISTED,
    ],
    "change": [
        ("PUT", KITCHEN, {"server_url": f" {URL} "}),
        ("PUT", KITCHEN, {"client_name": "Oven"}),
        ("PUT", KITCHEN, {"server_url": URL, "client_name": "Oven"}),
        ("PUT", KITCHEN, {}),
        ("PUT", KITCHEN, {"id": "elsewhere", "unknown_key": 1}),
        LISTED,
    ],
    "change_refused": [
        ("PUT", GHOST, {"server_url": URL}),
        ("PUT", GHOST, {"server_url": 5}),
        *(("PUT", KITCHEN, {"server_url": url}) for url in BAD_URLS),
        ("PUT", KITCHEN, {"client_name": 5}),
        ("PUT", KITCHEN, {"client_name": None}),
        ("PUT", KITCHEN, Raw("{not json")),
        ("PUT", GHOST, Raw("{not json")),
        LISTED,
    ],
    "remove": [
        ("DELETE", KITCHEN, None),
        ("DELETE", KITCHEN, None),
        ("DELETE", GHOST, None),
        LISTED,
        add("kitchen"),
        LISTED,
    ],
    # v1 changes a config that can't be saved.
    "safe_mode": [
        LISTED,
        add("office"),
        ("PUT", KITCHEN, {"client_name": "Oven"}),
        ("DELETE", f"{SERVERS}/living-room", None),
        LISTED,
    ],
    "unavailable": [
        LISTED,
        add("office"),
        ("PUT", KITCHEN, {"client_name": "Oven"}),
        ("DELETE", KITCHEN, None),
        ("PUT", GHOST, Raw("{not json")),
    ],
}


@pytest.fixture
def ledfx() -> MagicMock:
    return fake_ledfx(CONFIG)


@pytest.mark.parametrize("name", sorted(SCENARIOS))
async def test_v1_sendspin_servers_are_unchanged(
    name: str, ledfx: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    for module in ("sendspin_servers", "sendspin_server"):
        monkeypatch.setattr(
            f"ledfx.api.{module}._sendspin_available", lambda: name != "unavailable"
        )
    core = MagicMock()
    ledfx.config_store.request_save = core.request_save
    ledfx.sendspin_servers.load = core.load_sendspin_servers
    ledfx.audio_service = core.audio_service
    if name == "safe_mode":
        enter_safe_mode(ledfx)
    endpoints = (SendspinServersEndpoint, SendspinServerEndpoint)

    records = await replay(build_app(ledfx, endpoints), SCENARIOS[name])

    did = [f"{call[0]}{call.args}" for call in core.mock_calls]
    check("sendspin_servers", name, [*records, {"ledfx": did}])


def test_every_golden_has_a_scenario() -> None:
    if not updating():
        assert golden_names("sendspin_servers") == set(SCENARIOS)
