"""GET changes nothing.

Every v2 GET route is called with fixture ids, with outbound HTTP blocked. It
must answer 200, leave the config as it was, and call nothing on the core
beyond the read verbs in READ_CALLS (so a destroy, create, save, event or
device write fails it). A new GET route whose path has a parameter fails here
until its id is added to PATH_PARAM_FIXTURES and the resource is seeded.
"""

import asyncio
import inspect
import re
import urllib.request
from collections.abc import Awaitable, Callable
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import quote
from uuid import UUID

import aiohttp
import pytest
import requests
from aiohttp import web
from aiohttp.test_utils import TestClient
from yarl import URL

from ledfx import behind_hubs
from ledfx.api.v2.core.app import BOUND_ROUTES_KEY, V2_PREFIX
from ledfx.api.v2.core.binding import LEDFX_KEY
from ledfx.api.v2.core.jobs import JOBS_KEY
from ledfx.api.v2.core.registry import load_plugin_registries
from ledfx.api.v2.core.router import RouteSpec, discover_routers
from ledfx.color import LEDFX_COLOR_IDS, LEDFX_GRADIENT_IDS
from ledfx.configuration.models import (
    DeviceEntry,
    EffectDefinition,
    HubEntry,
    IntegrationEntry,
    Playlist,
    Scene,
    SendspinServerConfig,
    SnapcastServerConfig,
    Venue,
)
from ledfx.devices import DeviceManager
from ledfx.drafts import Draft, DraftEffect
from ledfx.effect_builder.description import read_description
from ledfx.effect_builder.version import version_of
from ledfx.integrations import IntegrationManager
from ledfx.integrations.qlc import QLC
from ledfx.nowplaying.service import NowPlayingService
from ledfx.playlists import PlaylistManager
from ledfx.scenes import SceneManager
from ledfx.utils import init_image_cache
from ledfx.venues import VenueManager
from ledfx.virtuals import Virtual
from ledfx.wled_effects import WledEffects
from tests.test_utilities.device_context import context_of_core
from tests.test_utilities.virtuals_core import (
    add_virtual,
    install_virtuals,
    no_render,
    stop_virtuals,
)

load_plugin_registries()

# Path parameter name -> the id of a resource _seed() creates.
PATH_PARAM_FIXTURES: dict[str, str] = {
    "virtual_id": "vrt_djb1rd0000",
    "device_id": "dev_str1p00000",
    "hub_id": "hub_server0000",
    "kind": "effect",
    "type": "rainbow",
    "job_id": "00000000-0000-4000-8000-000000000001",
    "effect_type": "rainbow",
    "preset_id": "reset",
    "scene_id": "scn_party00000",
    "playlist_id": "pls_ev3n1ng000",
    "server_id": "kitchen",
    "pad_set_id": "ven_stage00000",
    "integration_id": "int_br0ker0000",
    # Built in, so they need no seeding.
    "language": "en",
    "license_id": "aiohttp",
    "color_id": LEDFX_COLOR_IDS["red"],
    "gradient_id": LEDFX_GRADIENT_IDS["Rainbow"],
    "mapping_id": "dmx_0123456789",
    "osc_mapping_id": "osc_0123456789",
    "effect_id": "eff_0000000001",
    "draft_id": "drf_0000000001",
    "part": "mask",
}
# Routes that only one type of integration has, and the id of one.
_INTEGRATION_WITH: dict[str, str] = {
    "/integrations/{integration_id}/listeners": "int_desk000000",
    "/integrations/{integration_id}/event-types": "int_desk000000",
    "/integrations/{integration_id}/widgets": "int_desk000000",
    "/integrations/{integration_id}/speakers": "int_r00ms00000",
    "/integrations/{integration_id}/mappings": "int_11ghts0000",
    "/integrations/{integration_id}/mappings/{mapping_id}": "int_11ghts0000",
    "/integrations/{integration_id}/dmx": "int_11ghts0000",
    "/integrations/{integration_id}/osc-mappings": "int_ph0ne00000",
    "/integrations/{integration_id}/osc-mappings/{osc_mapping_id}": "int_ph0ne00000",
    "/integrations/{integration_id}/osc": "int_ph0ne00000",
    "/integrations/{integration_id}/devices/{device_id}/wled-effect": "int_s0vnd00000",
}
# Only an effect with parts has these.
_VIRTUAL_WITH: dict[str, str] = {
    "/virtuals/{virtual_id}/effect/parts/{part}": "vrt_b1ender000",
}

# The value of each query parameter that a route can't do without.
QUERY_PARAM_FIXTURES: dict[str, str] = {
    "src": "builtin://skull.gif",
    "path": "led.png",  # test_get_is_safe puts it there
}

# The only calls a GET may make on the fake core (the last name of each
# recorded call). Anything else (save, fire_event, destroy, create, flush,
# set_effect, ...) fails the test.
READ_CALLS = frozenset(
    {
        "get",
        "values",
        "items",
        "keys",
        "virtual_entry",
        "device_entry",
        "serialise",
        "is_running",  # assert_loop_thread asks the loop
        "look_at",  # DerivedChanges compares, and changes none of what it reads
        "watch",  # FrameTimer measures how fast a light is drawn
        "watch()",  # until that is called
        "clients",  # who watches the previews
        "record",  # the same for all draws and previews, for a support package
        "record()",
        "add_listener",  # the same for what happens meanwhile, such as a new effect
        "add_listener()",
        "count_listeners",
        "__bool__",
        "look_soon",  # the same, when a hub that was asked has another answer now
        "__iter__",
        "__contains__",
        "__len__",
        "__getitem__",
    }
)


def _get_routes() -> list[RouteSpec]:
    builtin, extensions = discover_routers()
    return sorted(
        (
            spec
            for router in (*builtin, *extensions)
            for spec in router.routes
            if spec.method.upper() == "GET"
        ),
        key=lambda spec: spec.path,
    )


GET_ROUTES = _get_routes()
# The websocket (101) answers a plain GET with a 400: test_websocket_route.py.
READ_ROUTES = [spec for spec in GET_ROUTES if spec.status != 101]


def _fill_path(path: str) -> str:
    """Substitute fixture ids into a route path, percent-encoded."""
    params = re.findall(r"\{([^}:]+)", path)
    missing = [name for name in params if name not in PATH_PARAM_FIXTURES]
    assert not missing, (
        f"GET {path}: no fixture id for {missing}; add it to "
        "PATH_PARAM_FIXTURES and seed the resource in _seed()"
    )
    ids = dict(PATH_PARAM_FIXTURES)
    if path in _INTEGRATION_WITH:
        ids["integration_id"] = _INTEGRATION_WITH[path]
    if path in _VIRTUAL_WITH:
        ids["virtual_id"] = _VIRTUAL_WITH[path]
    return re.sub(
        r"\{([^}:]+)(?::[^}]*)?\}", lambda m: quote(ids[m.group(1)], safe=""), path
    )


async def _seed(app: web.Application, monkeypatch: pytest.MonkeyPatch) -> None:
    """Create the resources PATH_PARAM_FIXTURES names."""
    # A real VirtualManager over the fake core. Its virtual has an effect
    # history and a stored effect whose plugin is gone, so nothing runs.
    core = app[LEDFX_KEY]
    assert isinstance(core, MagicMock)
    monkeypatch.setattr(Virtual, "draw_frame", no_render)
    core.config.effect_definitions["eff_0000000001"] = EffectDefinition(
        name="Mine", definition={"version": 1, "nodes": [], "output": None}
    )
    install_virtuals(core)
    nothing_drawn = read_description({"version": 1, "nodes": [], "output": None})
    core.drafts._drafts["drf_0000000001"] = Draft(
        id="drf_0000000001",
        name="Mine",
        effect_id=None,
        description=nothing_drawn,
        duration_s=60,
        effect=DraftEffect(
            core, "", version_of(nothing_drawn, core.palette), MagicMock()
        ),
    )
    core.config.devices = [
        DeviceEntry(
            id="dev_str1p00000",
            type="ddp",
            config={"name": "Strip", "ip_address": "strip.test", "pixel_count": 50},
        ),
        DeviceEntry(id="gone", type="gone", config={"name": "Gone"}),
    ]
    core.devices = DeviceManager(core, context_of_core(core))
    core.devices.create_from_config(core.config.devices)
    core.config.integrations = [
        IntegrationEntry(id="int_br0ker0000", type="mqtt", config={"name": "Broker"}),
        IntegrationEntry(id="gone", type="gone", config={"name": "Gone"}),
        IntegrationEntry(id="int_mvs1c00000", type="spotify", config={"name": "Music"}),
        IntegrationEntry(id="int_desk000000", type="qlc", config={"name": "Desk"}),
        IntegrationEntry(
            id="int_11ghts0000",
            type="dmx_input",
            config={"name": "Lights"},
            data={"mappings": [{"type": "trigger", "id": "dmx_0123456789"}]},
        ),
        IntegrationEntry(
            id="int_ph0ne00000",
            type="osc_control",
            config={"name": "Phone"},
            data={
                "mappings": [
                    {
                        "id": "osc_0123456789",
                        "message": "/off",
                        "action": {"type": "lights_off"},
                    }
                ]
            },
        ),
        IntegrationEntry(
            id="int_s0vnd00000", type="wled_audio_sync", config={"name": "Sound"}
        ),
        IntegrationEntry(
            id="int_r00ms00000", type="music_assistant", config={"name": "Rooms"}
        ),
    ]
    core.integrations = IntegrationManager(core)
    core.integrations.create_from_config(core.config.integrations)
    # A connection to QLC+, which has no widgets.
    desk = core.integrations.get("int_desk000000")
    assert isinstance(desk, QLC)
    desk._client = MagicMock(read_console=AsyncMock(return_value=[]))
    rooms = core.integrations.get("int_r00ms00000")
    monkeypatch.setattr(rooms, "speakers", MagicMock(return_value=[]))
    # A WLED, which has no effects.
    sound = core.integrations.get("int_s0vnd00000")
    nothing_to_choose = WledEffects(
        is_on=True, runs_playlist=False, effects=[], segments=[]
    )
    monkeypatch.setattr(
        sound, "wled_effects", AsyncMock(return_value=nothing_to_choose)
    )
    add_virtual(
        core,
        "vrt_djb1rd0000",
        "dj bird",
        [["dev_str1p00000", 0, 49, False]],
        effect={"type": "gone", "config": {"x": 1}},
        effects={
            "rainbow": {"type": "rainbow", "config": {"speed": 2.0}},
            "gone": {"type": "gone", "config": {"x": 1}},
        },
    )
    mask = {"type": "single_color", "config": {"color": "red"}}
    add_virtual(
        core,
        "vrt_b1ender000",
        "Wall",
        [["dev_str1p00000", 0, 49, False]],
        effect={"type": "blender", "config": {}, "parts": {"mask": mask}},
    )
    server = HubEntry(
        id="hub_server0000", type="openrgb", name="PC", address="192.0.2.9", port=6742
    )
    core.config.hubs = [server]
    monkeypatch.setattr(behind_hubs, "ask_for_devices", AsyncMock(return_value=[]))
    core.config.venues = {"ven_stage00000": Venue(name="Stage")}
    core.venues = VenueManager(core)
    rainbow = {"type": "rainbow", "preset": "reset"}
    party = {"name": "Party", "virtuals": {"vrt_djb1rd0000": rainbow}}
    core.config.scenes = {"scn_party00000": Scene.model_validate(party)}
    core.scenes = SceneManager(core)
    core.config.playlists = {
        "pls_ev3n1ng000": Playlist(id="pls_ev3n1ng000", name="Evening", items=[])
    }
    core.playlists = PlaylistManager(core)
    monkeypatch.setattr("ledfx.sendspin.SENDSPIN_AVAILABLE", True)
    core.config.sendspin_servers["kitchen"] = SendspinServerConfig()
    core.config.snapcast_servers["kitchen"] = SnapcastServerConfig(host="snap.test")
    core.now_playing = NowPlayingService(core)

    async def nothing() -> None:
        """Work that is done at once."""

    job_id = UUID(PATH_PARAM_FIXTURES["job_id"])
    with patch("ledfx.api.v2.core.jobs.uuid4", return_value=job_id):
        app[JOBS_KEY].start("discover-wled", nothing())
    await asyncio.gather(*app[JOBS_KEY]._tasks.values())  # it tells that it ended


def _block_outbound(
    monkeypatch: pytest.MonkeyPatch, client: TestClient[web.Request, web.Application]
) -> list[str]:
    """Stub every HTTP client LedFx uses; return the list of blocked calls."""
    blocked: list[str] = []
    real_request: Callable[..., Awaitable[aiohttp.ClientResponse]] = (
        aiohttp.ClientSession._request
    )

    async def aiohttp_request(
        self: aiohttp.ClientSession,
        method: str,
        str_or_url: str | URL,
        **kwargs: object,
    ) -> aiohttp.ClientResponse:
        url = URL(str_or_url)
        if (url.host, url.port) == (client.host, client.port):
            return await real_request(self, method, str_or_url, **kwargs)
        blocked.append(f"aiohttp {method} {url}")
        raise AssertionError(f"GET made an outbound request: {url}")

    def urllib_open(
        self: urllib.request.OpenerDirector,
        fullurl: object,
        *args: object,
        **kwargs: object,
    ) -> object:
        url = getattr(fullurl, "full_url", fullurl)
        blocked.append(f"urllib {url}")
        raise AssertionError(f"GET made an outbound request: {url}")

    def requests_request(
        self: requests.Session, method: str, url: str, *args: object, **kwargs: object
    ) -> requests.Response:
        blocked.append(f"requests {method} {url}")
        raise AssertionError(f"GET made an outbound request: {url}")

    monkeypatch.setattr(aiohttp.ClientSession, "_request", aiohttp_request)
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", urllib_open)
    monkeypatch.setattr(requests.Session, "request", requests_request)
    return blocked


def test_fill_path_requires_a_fixture_for_every_param(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(PATH_PARAM_FIXTURES, "known_id", "a/b")
    assert _fill_path("/things/{known_id}") == "/things/a%2Fb"
    with pytest.raises(AssertionError, match="no fixture id for \\['thing_id'\\]"):
        _fill_path("/things/{thing_id}")


def test_layer_get_routes_are_discovered() -> None:
    # Guards against discovery silently returning nothing, which would leave
    # test_get_is_safe with no cases.
    assert {
        "/system",
        "/openapi.json",
        "/docs",
        "/docs/scalar.standalone.js",
        "/virtuals",
        "/virtuals/{virtual_id}",
        "/virtuals/{virtual_id}/effect",
        "/virtuals/{virtual_id}/effect-history",
        "/devices",
        "/devices/{device_id}",
        "/devices/{device_id}/removal",
        "/hubs/{hub_id}/removal",
        "/virtuals/{virtual_id}/removal",
        "/scenes/{scene_id}/removal",
        "/jobs/{job_id}",
        "/scenes",
        "/scenes/{scene_id}",
        "/playlists",
        "/playlists/{playlist_id}",
        "/playlist-player",
        "/sendspin-servers",
        "/sendspin-servers/{server_id}",
        "/snapcast-servers",
        "/snapcast-servers/{server_id}",
        "/now-playing",
        "/hubs",
        "/hubs/{hub_id}",
        "/hubs/{hub_id}/available-devices",
        "/pad-sets",
        "/pad-sets/{pad_set_id}",
        "/song-moments",
        "/integrations",
        "/integrations/{integration_id}",
        *_INTEGRATION_WITH,
    } <= {spec.path for spec in GET_ROUTES}


async def test_every_get_route_is_covered(
    v2_client: TestClient[web.Request, web.Application],
) -> None:
    mounted = {
        route.spec.path
        for route in v2_client.app[BOUND_ROUTES_KEY]
        if route.spec.method.upper() == "GET"
    }
    assert mounted == {spec.path for spec in GET_ROUTES}


@pytest.mark.parametrize(
    "spec", READ_ROUTES, ids=[spec.handler.__name__ for spec in READ_ROUTES]
)
async def test_get_is_safe(
    spec: RouteSpec,
    v2_client: TestClient[web.Request, web.Application],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    path = _fill_path(spec.path)
    query = {
        name: value
        for name, value in QUERY_PARAM_FIXTURES.items()
        if name in inspect.signature(spec.handler).parameters
    }
    await _seed(v2_client.app, monkeypatch)
    v2_client.app[LEDFX_KEY].config_dir = str(tmp_path)
    init_image_cache(str(tmp_path))
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / QUERY_PARAM_FIXTURES["path"]).write_bytes(b"a picture")
    blocked = _block_outbound(monkeypatch, v2_client)
    core = v2_client.app[LEDFX_KEY]
    assert isinstance(core, MagicMock)  # tests/api_v2/conftest.py: fake_ledfx()
    before = len(core.mock_calls)
    config_before = core.config.model_dump()

    resp = await v2_client.get(V2_PREFIX + path, params=query)
    calls = core.mock_calls[before:]
    stop_virtuals(core)
    assert core.drawing.stop(5)

    assert not blocked, f"GET {spec.path} reached the network: {blocked}"
    assert resp.status == 200, await resp.text()
    assert core.config.model_dump() == config_before, (
        f"GET {spec.path} changed the config"
    )
    writes = [
        name
        for name, _args, _kwargs in calls
        if name.rsplit(".", 1)[-1] not in READ_CALLS
    ]
    assert not writes, f"GET {spec.path} called non-read methods: {writes}"
