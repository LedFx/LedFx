"""Whatever a v2 route changes in what LedFx answers, LedFx also says it in a
change notice. Otherwise an open page shows the old state until a reload."""

import asyncio
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from unittest.mock import MagicMock, patch
from urllib.parse import quote

import pytest
from aiohttp import FormData

from ledfx.api.v2.core.router import discover_routers
from ledfx.api.v2.models.live import ResourceNotice
from ledfx.api.v2.resource_notices import event_types_about, notices_of
from ledfx.assets import Assets
from ledfx.audio_inputs import input_id
from ledfx.configuration.fields import VirtualId
from ledfx.configuration.migration_report import write_report
from ledfx.configuration.migrations.report import MigrationReport
from ledfx.configuration.models import OneshotParams
from ledfx.derived_changes import DerivedChanges
from ledfx.effect_builder.description import read_description
from ledfx.events import Event, Resource
from ledfx.finding import Seen
from ledfx.ids import ids_from
from ledfx.integrations import IntegrationManager
from ledfx.nowplaying.service import NowPlayingService
from ledfx.playlists import PlaylistManager
from ledfx.scenes import SceneManager
from ledfx.silence_scene import SilenceSceneController
from ledfx.updates import Release
from ledfx.venues import VenueManager
from tests.api_v2.live_client import Json
from tests.api_v2.test_images_routes import png, upload
from tests.api_v2.virtuals_client import IDS, Client, core_of
from tests.test_audio_input_choice import list_devices
from tests.test_utilities.device_core import core_on_a_fake_network
from tests.test_utilities.listed_ids import ListedIdSource
from tests.test_utilities.palette import color_id, gradient_id
from tests.test_utilities.virtuals_core import add_venue, cfg

# What each GET shows.
SHOWS: Mapping[str, Resource] = {
    "/assets": Resource.ASSET,
    "/audio/devices": Resource.AUDIO_DEVICE,
    "/clients": Resource.CLIENT,
    "/colors": Resource.COLOR,
    "/colors/{color_id}": Resource.COLOR,
    "/config": Resource.CONFIG,
    "/devices": Resource.DEVICE,
    "/devices/{device_id}": Resource.DEVICE,
    "/effects": Resource.EFFECT,
    "/effects/{effect_id}": Resource.EFFECT,
    "/effect-drafts": Resource.EFFECT_DRAFT,
    "/effect-drafts/{draft_id}": Resource.EFFECT_DRAFT,
    "/effects/{effect_id}/presets": Resource.PRESET,
    "/found-devices": Resource.FOUND_DEVICE,
    "/gradients": Resource.GRADIENT,
    "/gradients/{gradient_id}": Resource.GRADIENT,
    "/hubs": Resource.HUB,
    "/hubs/{hub_id}": Resource.HUB,
    "/integrations": Resource.INTEGRATION,
    "/integrations/{integration_id}": Resource.INTEGRATION,
    "/integrations/{integration_id}/listeners": Resource.INTEGRATION,
    "/integrations/{integration_id}/mappings": Resource.INTEGRATION,
    "/integrations/{integration_id}/osc-mappings": Resource.INTEGRATION,
    "/jobs/{job_id}": Resource.JOB,
    "/now-playing": Resource.NOW_PLAYING,
    "/playlist-player": Resource.PLAYLIST_PLAYER,
    "/playlists": Resource.PLAYLIST,
    "/playlists/{playlist_id}": Resource.PLAYLIST,
    "/scenes": Resource.SCENE,
    "/scenes/{scene_id}": Resource.SCENE,
    "/schemas": Resource.SCHEMA,
    "/schemas/{kind}": Resource.SCHEMA,
    "/schemas/{kind}/{type}": Resource.SCHEMA,
    "/sendspin-servers": Resource.SENDSPIN_SERVER,
    "/sendspin-servers/{server_id}": Resource.SENDSPIN_SERVER,
    "/snapcast-servers": Resource.SNAPCAST_SERVER,
    "/song-moments": Resource.SONG_MOMENT,
    "/snapcast-servers/{server_id}": Resource.SNAPCAST_SERVER,
    "/system": Resource.SYSTEM,
    "/system/migration-report": Resource.MIGRATION_REPORT,
    "/system/problem-recording": Resource.PROBLEM_RECORDING,
    "/system/update": Resource.UPDATE,
    "/pad-sets": Resource.PAD_SET,
    "/pad-sets/{pad_set_id}": Resource.PAD_SET,
    "/virtuals": Resource.VIRTUAL,
    "/virtuals/{virtual_id}": Resource.VIRTUAL,
    "/virtuals/{virtual_id}/effect": Resource.VIRTUAL,
    "/virtuals/{virtual_id}/effect-history": Resource.VIRTUAL,
    "/virtuals/{virtual_id}/effect/parts/{part}": Resource.VIRTUAL,
}
# These show nothing that changes while LedFx runs.
NEVER_CHANGES = frozenset(
    {
        "/assets/accepted-types",
        "/effect-node-types",
        "/effect-recipes",
        "/licenses",
        "/licenses/{license_id}",
        "/system/crash-report-example",
        "/translations",
        "/translations/{language}",
        "/openapi.json",
        "/asyncapi.json",
        "/docs",
        "/docs/",
        "/docs/scalar.standalone.js",
        "/websocket",
    }
)
# These change without a notice of their own.
NO_NOTICE = frozenset(
    {
        "/assets/usage",  # it follows virtuals, scenes, presets and playlists
        "/colors/{color_id}/usage",  # it follows virtuals, scenes and presets
        "/effects/{effect_id}/usage",  # the same
        "/config/export",  # it holds everything
        "/system/support-package",  # the same, and the log
        "/devices/{device_id}/removal",  # it follows the device and the virtuals
        "/effects/{effect_id}/presets/{preset_id}",  # the notice has the type
        "/gradients/{gradient_id}/usage",  # it follows virtuals, scenes and presets
        "/hubs/{hub_id}/available-devices",  # the bridge or server is asked each time
        "/hubs/{hub_id}/removal",  # it follows the devices and the virtuals
        "/image-cache",  # LedFx changes it whenever it shows a picture
        "/images/content",  # it follows the asset, or the web
        "/images/frames",  # the same
        "/images/gradients",  # the same
        "/images/thumbnail",  # the same
        # LedFx asks the WLED each time
        "/integrations/{integration_id}/devices/{device_id}/wled-effect",
        "/integrations/{integration_id}/dmx",  # many times a second
        "/integrations/{integration_id}/event-types",  # it follows the scenes
        "/integrations/{integration_id}/mappings/{mapping_id}",  # the list has it
        "/integrations/{integration_id}/osc",  # many times a second
        "/integrations/{integration_id}/osc-mappings/{osc_mapping_id}",  # as above
        "/integrations/{integration_id}/speakers",  # read when a person chooses one
        "/integrations/{integration_id}/widgets",  # LedFx asks QLC+ each time
        "/scenes/{scene_id}/removal",  # it follows what uses the scene
        "/serial-ports",  # LedFx looks when it is asked
        "/virtuals/{virtual_id}/removal",  # it follows what uses the virtual
        "/virtuals/{virtual_id}/presets",  # it follows the virtual and the presets
    }
)


def _drop_what_has_no_notice(resource: Resource, answer: Json) -> None:
    """Take out what follows another resource, whose notice says it
    (docs/api_v2.md), and the time left, which runs down by itself."""
    # An effect may be null, and the effects a virtual remembers are a list.
    if resource is Resource.VIRTUAL and isinstance(answer, dict):
        answer.pop("matching_preset_id", None)
    if resource is Resource.SCENE:
        for entry in cast(list[Json], answer["virtuals"]):
            entry.pop("matching_preset_id", None)
            if entry.get("preset"):
                del entry["effect"]
    if resource is Resource.PLAYLIST_PLAYER:
        del answer["remaining_ms"]


@dataclass(frozen=True)
class Call:
    """A request that a route accepts, on the core of v2_ledfx()."""

    path: str
    body: Mapping[str, object] | None = None
    form: Callable[[], FormData] | None = None  # in the place of a body


BIRD = f"/virtuals/{IDS.bird}"
WALL_PARTS = "/virtuals/vrt_wa11000000/effect/parts"
CORAL = color_id(0)
DAWN = gradient_id(0)
DAWN_VALUE = "linear-gradient(90deg, #ff0000 0%, #ffff00 100%)"
WHITE = {"color": "white", "hold_ms": 100}
DESK = "/integrations/int_desk000000"
RAINBOW_LISTENER = "lst_0000000001"
MIXER = "/integrations/int_m1xer00000"
MATRIX_MAPPING = "dmx_0000000001"
PHONE = "/integrations/int_ph0ne00000"
OFF_MESSAGE = "osc_0000000001"
SONG_MOMENT = "mom_0000000001"
WAVE = "eff_0000000001"
DRAFT = "drf_0000000001"
FLASH = "fls_0000000001"
SERVER = "hub_server0000"
NEW_RELEASE = Release("99.0.0", datetime.now(UTC), "https://example.com", "")
NOTHING: Json = {"version": 1, "nodes": [], "output": None}

# One for each route that is not a GET.
CALLS: Mapping[str, Call] = {
    "PATCH /config": Call(
        "/config", {"port": 8899, "audio": {"audio_device_id": input_id("ALSA: Line")}}
    ),
    "POST /assets": Call("/assets", form=lambda: upload("new.png", png())),
    "DELETE /assets": Call("/assets?path=bird.png"),
    "POST /colors": Call("/colors", {"name": "New", "value": "#010203"}),
    "PATCH /colors/{color_id}": Call(f"/colors/{CORAL}", {"value": "#040506"}),
    "DELETE /colors/{color_id}": Call(f"/colors/{CORAL}"),
    "POST /gradients": Call("/gradients", {"name": "New", "value": DAWN_VALUE}),
    "PATCH /gradients/{gradient_id}": Call(f"/gradients/{DAWN}", {"name": "Dusk"}),
    "DELETE /gradients/{gradient_id}": Call(f"/gradients/{DAWN}"),
    "POST /devices": Call(
        "/devices", {"type": "dummy", "config": {"name": "New", "pixel_count": 5}}
    ),
    "PATCH /devices/{device_id}": Call(
        f"/devices/{IDS.strip}", {"config": {"name": "Shelf"}}
    ),
    "DELETE /devices/{device_id}": Call(f"/devices/{IDS.strip}"),
    "PUT /devices/{device_id}/test-pattern": Call(
        f"/devices/{IDS.strip}/test-pattern",
        {"parts": [{"start": 0, "end": 4, "color": "red"}]},
    ),
    "DELETE /devices/{device_id}/test-pattern": Call(
        f"/devices/{IDS.strip}/test-pattern"
    ),
    "PATCH /system/migration-report": Call(
        "/system/migration-report", {"acknowledged": True}
    ),
    "POST /system/problem-recording/start": Call("/system/problem-recording/start"),
    "POST /effects": Call("/effects", {"name": "New", "definition": NOTHING}),
    "PUT /effects/{effect_id}": Call(
        f"/effects/{WAVE}", {"name": "Our wave", "definition": NOTHING}
    ),
    "DELETE /effects/{effect_id}": Call(f"/effects/{WAVE}"),
    "POST /effect-drafts": Call(
        "/effect-drafts", {"definition": NOTHING, "virtual_id": IDS.matrix}
    ),
    "PATCH /effect-drafts/{draft_id}": Call(
        f"/effect-drafts/{DRAFT}", {"definition": NOTHING}
    ),
    "DELETE /effect-drafts/{draft_id}": Call(f"/effect-drafts/{DRAFT}"),
    "POST /effect-drafts/{draft_id}/save": Call(
        f"/effect-drafts/{DRAFT}/save", {"name": "New"}
    ),
    "POST /effects/{effect_id}/presets": Call(
        "/effects/rainbow/presets", {"name": "New", "config": {"speed": 1.0}}
    ),
    "PATCH /effects/{effect_id}/presets/{preset_id}": Call(
        "/effects/rainbow/presets/slow", {"name": "Calm"}
    ),
    "DELETE /effects/{effect_id}/presets/{preset_id}": Call(
        "/effects/texter2d/presets/title"
    ),
    "PATCH /found-devices/{key}": Call(
        "/found-devices/wled_aabbccddeeff", {"ignored": True}
    ),
    # Nothing listens at these ports, which a server may be added for.
    "POST /hubs": Call("/hubs", {"type": "openrgb", "address": "127.0.0.1", "port": 2}),
    "PATCH /hubs/{hub_id}": Call(f"/hubs/{SERVER}", {"name": "Tower"}),
    "DELETE /hubs/{hub_id}": Call(f"/hubs/{SERVER}"),
    "POST /integrations": Call(
        "/integrations", {"type": "spotify", "config": {"name": "Songs"}}
    ),
    "PATCH /integrations/{integration_id}": Call(
        "/integrations/int_mvs1c00000", {"config": {"name": "Tunes"}}
    ),
    "DELETE /integrations/{integration_id}": Call("/integrations/int_mvs1c00000"),
    "POST /integrations/{integration_id}/listeners": Call(
        f"{DESK}/listeners",
        {
            "event_type": "scene_activated",
            "filters": [{"name": "scene_id", "value": "scn_party00000"}],
            "values": [{"widget_id": "3", "value": 128}],
        },
    ),
    "PATCH /integrations/{integration_id}/listeners/{listener_id}": Call(
        f"{DESK}/listeners/{RAINBOW_LISTENER}", {"active": False}
    ),
    "DELETE /integrations/{integration_id}/listeners/{listener_id}": Call(
        f"{DESK}/listeners/{RAINBOW_LISTENER}"
    ),
    "POST /integrations/{integration_id}/mappings": Call(
        f"{MIXER}/mappings",
        {
            "type": "color",
            "channels": {"r": 4, "g": 5, "b": 6},
            "virtual_id": IDS.bird,
        },
    ),
    "PUT /integrations/{integration_id}/mappings/{mapping_id}": Call(
        f"{MIXER}/mappings/{MATRIX_MAPPING}",
        {
            "type": "trigger",
            "channels": {"button": 7},
            "pad_set_id": "ven_stage00000",
            "pad_index": 0,
        },
    ),
    "PATCH /integrations/{integration_id}/mappings/{mapping_id}": Call(
        f"{MIXER}/mappings/{MATRIX_MAPPING}", {"active": False}
    ),
    "DELETE /integrations/{integration_id}/mappings/{mapping_id}": Call(
        f"{MIXER}/mappings/{MATRIX_MAPPING}"
    ),
    "POST /integrations/{integration_id}/osc-mappings": Call(
        f"{PHONE}/osc-mappings",
        {"message": "/fader", "action": {"type": "brightness"}},
    ),
    "PATCH /integrations/{integration_id}/osc-mappings/{osc_mapping_id}": Call(
        f"{PHONE}/osc-mappings/{OFF_MESSAGE}", {"active": False}
    ),
    "DELETE /integrations/{integration_id}/osc-mappings/{osc_mapping_id}": Call(
        f"{PHONE}/osc-mappings/{OFF_MESSAGE}"
    ),
    "POST /song-moments": Call(
        "/song-moments",
        {
            "scene_id": "scn_ca1m000000",
            "title": "Two",
            "artist": "Band",
            "duration_ms": 200_000,
            "position_ms": 0,
        },
    ),
    "PATCH /song-moments/{song_moment_id}": Call(
        f"/song-moments/{SONG_MOMENT}", {"scene_id": "scn_ca1m000000"}
    ),
    "DELETE /song-moments/{song_moment_id}": Call(f"/song-moments/{SONG_MOMENT}"),
    "POST /logs": Call("/logs", {"text": "Hello"}),
    "PATCH /now-playing": Call(
        "/now-playing", {"config": {"gradient": {"enabled": True}}}
    ),
    "POST /playlists": Call("/playlists", {"name": "New", "every_scene": True}),
    "PATCH /playlists/{playlist_id}": Call(
        "/playlists/pls_n1ght00000", {"mode": "shuffle"}
    ),
    "DELETE /playlists/{playlist_id}": Call("/playlists/pls_n1ght00000"),
    "POST /playlists/{playlist_id}/start": Call("/playlists/pls_a110000000/start"),
    "PATCH /playlist-player": Call("/playlist-player", {"paused": True}),
    "POST /playlist-player/stop": Call("/playlist-player/stop"),
    "POST /playlist-player/next": Call("/playlist-player/next"),
    "POST /playlist-player/previous": Call("/playlist-player/previous"),
    "POST /scenes": Call("/scenes", {"name": "New"}),
    "PATCH /scenes/{scene_id}": Call("/scenes/scn_party00000", {"name": "Night"}),
    "DELETE /scenes/{scene_id}": Call("/scenes/scn_party00000"),
    "POST /scenes/{scene_id}/activate": Call("/scenes/scn_party00000/activate"),
    "POST /scenes/{scene_id}/deactivate": Call("/scenes/scn_party00000/deactivate"),
    "POST /scenes/{scene_id}/snapshot": Call("/scenes/scn_party00000/snapshot", {}),
    "POST /sendspin-servers": Call(
        "/sendspin-servers", {"name": "Bath", "server_url": "ws://bath.test:8927/"}
    ),
    "PATCH /sendspin-servers/{server_id}": Call(
        "/sendspin-servers/kitchen", {"client_name": "Lights"}
    ),
    "DELETE /sendspin-servers/{server_id}": Call("/sendspin-servers/kitchen"),
    "POST /snapcast-servers": Call(
        "/snapcast-servers", {"name": "Bath", "host": "192.0.2.9"}
    ),
    "PATCH /snapcast-servers/{server_id}": Call(
        "/snapcast-servers/kitchen", {"client_name": "Lights"}
    ),
    "DELETE /snapcast-servers/{server_id}": Call("/snapcast-servers/kitchen"),
    "PATCH /system": Call("/system", {"lights_off": True}),
    "POST /system/update/check": Call("/system/update/check"),
    "POST /pad-sets": Call(
        "/pad-sets", {"name": "New", "virtual_ids": [IDS.bird], "move": True}
    ),
    "PATCH /pad-sets/{pad_set_id}": Call("/pad-sets/ven_stage00000", {"name": "Bar"}),
    "DELETE /pad-sets/{pad_set_id}": Call("/pad-sets/ven_stage00000"),
    "PUT /pad-sets/{pad_set_id}/active-pad": Call(
        "/pad-sets/ven_stage00000/active-pad", {"pad_index": 1}
    ),
    "DELETE /pad-sets/{pad_set_id}/active-pad": Call(
        "/pad-sets/ven_stage00000/active-pad"
    ),
    "POST /virtuals": Call("/virtuals", {"config": {"name": "New"}}),
    "PATCH /virtuals/{virtual_id}": Call(
        BIRD,
        {
            "segments": [{"device_id": IDS.strip, "start": 0, "end": 29}],
        },
    ),
    "POST /virtuals/{virtual_id}/duplicate": Call(
        f"{BIRD}/duplicate", {"name": "Copy"}
    ),
    "DELETE /virtuals/{virtual_id}": Call(BIRD),
    "PUT /virtuals/{virtual_id}/effect": Call(
        f"{BIRD}/effect", {"type": "single_color"}
    ),
    "PATCH /virtuals/{virtual_id}/effect": Call(
        f"{BIRD}/effect", {"config": {"speed": 2.5}}
    ),
    "DELETE /virtuals/{virtual_id}/effect": Call(f"{BIRD}/effect"),
    "PUT /virtuals/{virtual_id}/effect/parts/{part}": Call(
        f"{WALL_PARTS}/background", {"type": "rainbow"}
    ),
    "PATCH /virtuals/{virtual_id}/effect/parts/{part}": Call(
        f"{WALL_PARTS}/mask", {"config": {"color": "red"}}
    ),
    "DELETE /virtuals/{virtual_id}/effect/parts/{part}": Call(f"{WALL_PARTS}/mask"),
    "POST /virtuals/{virtual_id}/effect/randomize": Call(f"{BIRD}/effect/randomize"),
    "POST /virtuals/{virtual_id}/effect/reset": Call(f"{BIRD}/effect/reset"),
    "DELETE /virtuals/{virtual_id}/effect-history/{effect_id}": Call(
        f"/virtuals/{IDS.empty}/effect-history/single_color"
    ),
    "POST /virtuals/{virtual_id}/restore-effect": Call(f"{BIRD}/restore-effect"),
    "POST /virtuals/clear-effects": Call("/virtuals/clear-effects", {}),
    "POST /virtuals/apply-config": Call("/virtuals/apply-config", {"brightness": 0.3}),
    "POST /virtuals/set-effect": Call("/virtuals/set-effect", {"type": "single_color"}),
    "POST /flashes": Call("/flashes", WHITE),
    "PATCH /flashes/{flash_id}": Call(f"/flashes/{FLASH}", {"hold_ms": 5}),
    "DELETE /flashes/{flash_id}": Call(f"/flashes/{FLASH}"),
    "DELETE /flashes": Call("/flashes"),
    "POST /virtuals/force-color": Call("/virtuals/force-color", {"color": "red"}),
    "POST /virtuals/{virtual_id}/force-color": Call(
        f"{BIRD}/force-color", {"color": "red"}
    ),
    "PUT /virtuals/{virtual_id}/calibration": Call(
        f"{BIRD}/calibration", {"duration_s": 60}
    ),
    "DELETE /virtuals/{virtual_id}/calibration": Call(f"{BIRD}/calibration"),
    "PUT /virtuals/{virtual_id}/highlight": Call(
        f"{BIRD}/highlight", {"device_id": IDS.strip, "start": 0, "end": 5}
    ),
    "DELETE /virtuals/{virtual_id}/highlight": Call(f"{BIRD}/highlight"),
    "POST /virtuals/{virtual_id}/copy-effect": Call(
        f"{BIRD}/copy-effect", {"virtual_ids": [IDS.matrix]}
    ),
    "POST /virtuals/{virtual_id}/apply-preset": Call(
        f"{BIRD}/apply-preset", {"type": "rainbow", "preset_id": "slow"}
    ),
    "POST /virtuals/{virtual_id}/save-preset": Call(
        f"{BIRD}/save-preset", {"name": "Slow"}
    ),
}
# The calls above that change nothing a GET shows.
SHOW_NO_CHANGE = frozenset(
    {
        "POST /logs",
        "PUT /devices/{device_id}/test-pattern",
        "DELETE /devices/{device_id}/test-pattern",
        "POST /flashes",
        "PATCH /flashes/{flash_id}",
        "DELETE /flashes/{flash_id}",
        "DELETE /flashes",
        "POST /virtuals/force-color",
        "POST /virtuals/{virtual_id}/force-color",
        "PUT /virtuals/{virtual_id}/calibration",
        "DELETE /virtuals/{virtual_id}/calibration",
        "PUT /virtuals/{virtual_id}/highlight",
        "DELETE /virtuals/{virtual_id}/highlight",
    }
)


# These are not called here: they need a network, end this LedFx, or change only
# what has no notice.
NOT_CALLED = frozenset(
    {
        "POST /config/import",  # LedFx restarts: every websocket ends
        "POST /config/reset",  # the same
        "POST /devices/{device_id}/activate",  # the device says when it is online
        "POST /devices/{device_id}/ping",  # it only measures
        "POST /discovery/launchpad",  # it only searches
        "POST /discovery/lifx",  # it only searches
        "POST /discovery/mqtt",  # it only searches
        "POST /discovery/music-assistant",  # it only searches
        "POST /audio/devices/refresh",  # the system's inputs change, not LedFx
        "POST /discovery/sendspin",  # it only searches
        "POST /effects/validate",  # it only checks
        "POST /discovery/wled",  # what it adds comes from DeviceManager.add()
        "DELETE /image-cache",  # the cache has no notice
        "POST /image-cache/refresh",  # the same
        "POST /jobs/{job_id}/cancel",  # test_jobs.py has its notices
        "POST /notifications",  # it shows on LedFx's computer
        # test_problem_recording_routes.py has the notices of these two
        "POST /system/problem-recording/stop",
        "DELETE /system/problem-recording",
        "POST /pairing",  # test_pairing_routes.py has the notices of what it adds
        "POST /hubs/{hub_id}/pairing",  # the same
        # test_wled_audio_sync.py has the notices of what it changes
        "POST /integrations/{integration_id}/devices/{device_id}/set-up",
        # It changes the WLED, and nothing that LedFx keeps
        "PATCH /integrations/{integration_id}/devices/{device_id}/wled-effect",
        # They change nothing in LedFx: the player tells what comes of them
        "POST /now-playing/play",
        "POST /now-playing/pause",
        "POST /now-playing/next",
        "POST /now-playing/previous",
        "POST /system/restart",  # every websocket ends
        "POST /system/shutdown",  # the same
        "POST /system/update/install",  # test_system_routes.py has its notices
    }
)


def _routes(*, reading: bool) -> set[str]:
    builtins, _extensions = discover_routers()
    return {
        spec.path if reading else f"{spec.method} {spec.path}"
        for router in builtins
        for spec in router.routes
        if (spec.method == "GET") is reading
    }


def test_every_route_has_its_place_here() -> None:
    assert _routes(reading=True) == set(SHOWS) | NEVER_CHANGES | NO_NOTICE
    assert _routes(reading=False) == set(CALLS) | NOT_CALLED


CONFIG: dict[str, object] = {
    "hubs": [
        {
            "id": SERVER,
            "type": "openrgb",
            "name": "OpenRGB server",
            "address": "127.0.0.1",
            "port": 1,
        }
    ],
    "devices": [
        {
            "id": IDS.strip,
            "type": "dummy",
            "config": {"name": "Strip", "pixel_count": 50},
        },
        {
            "id": IDS.matrix_device,
            "type": "dummy",
            "config": {"name": "Matrix", "pixel_count": 64},
        },
        {
            "id": "dev_wa11000000",
            "type": "dummy",
            "config": {"name": "Wall", "pixel_count": 64},
        },
    ],
    "virtuals": [
        {
            "id": IDS.bird,
            "config": {"name": "DJ Bird"},
            "segments": [[IDS.strip, 0, 49, False]],
        },
        {
            "id": IDS.empty,
            "config": {"name": "Empty"},
            "segments": [],
            "effects": {
                "single_color": {"type": "single_color", "config": {"color": CORAL}}
            },
        },
        {
            "id": IDS.matrix,
            "is_device": IDS.matrix_device,
            "config": {"name": "Matrix"},
            "segments": [[IDS.matrix_device, 0, 63, False]],
        },
        {
            "id": "vrt_wa11000000",
            "is_device": "dev_wa11000000",
            "config": {"name": "Wall"},
            "segments": [["dev_wa11000000", 0, 63, False]],
            "effect": {
                "type": "blender",
                "config": {},
                "parts": {"mask": {"type": "single_color", "config": {}}},
            },
        },
    ],
    "user_presets": {
        "rainbow": {"slow": {"name": "Slow", "config": {"speed": 0.5}}},
        "texter2d": {"title": {"name": "Title", "config": {}}},
    },
    "scenes": {
        "scn_party00000": {
            "name": "Party",
            "virtuals": {
                IDS.bird: {"action": "activate", "type": "single_color", "config": {}}
            },
        },
        "scn_ca1m000000": {
            "name": "Calm",
            "virtuals": {
                IDS.bird: {"action": "activate", "type": "rainbow", "preset": "slow"}
            },
        },
    },
    "playlists": {
        "pls_n1ght00000": {
            "id": "pls_n1ght00000",
            "name": "Night",
            "items": [{"scene_id": "scn_party00000"}, {"scene_id": "scn_ca1m000000"}],
            "default_duration_ms": 60_000,
        },
        "pls_a110000000": {"id": "pls_a110000000", "name": "All", "items": []},
    },
    "startup_scene_id": "scn_party00000",
    "user_colors": {CORAL: {"name": "Coral", "value": "#ff7f50"}},
    "user_gradients": {DAWN: {"name": "Dawn", "value": DAWN_VALUE}},
    "effect_definitions": {WAVE: {"name": "My wave", "definition": NOTHING}},
    "now_playing": {
        "gradient": {"virtual_ids": [IDS.bird]},
        "track_text": {"virtual_ids": [IDS.matrix], "preset": "title"},
    },
    "sendspin_servers": {"kitchen": {"server_url": "ws://kitchen.test:8927/"}},
    "snapcast_servers": {"kitchen": {"host": "192.0.2.1"}},
    "song_moments": [
        {
            "id": SONG_MOMENT,
            "scene_id": "scn_party00000",
            "title": "Song One",
            "position_ms": 0,
        }
    ],
    "integrations": [
        {
            "id": "int_mvs1c00000",
            "type": "spotify",
            "config": {"name": "Music"},
        },
        {
            "id": "int_desk000000",
            "type": "qlc",
            "config": {"name": "Desk", "ip_address": "192.0.2.7"},
            "data": [
                [
                    "effect_set",
                    {"effect_name": "Rainbow"},
                    True,
                    {"1": 255},
                    RAINBOW_LISTENER,
                ]
            ],
        },
        {
            "id": "int_m1xer00000",
            "type": "dmx_input",
            "config": {"name": "Mixer"},
            "data": {
                "mappings": [
                    {
                        "id": MATRIX_MAPPING,
                        "type": "color",
                        "channels": [1, 2, 3],
                        "virtual_id": IDS.matrix,
                    }
                ]
            },
        },
        {
            "id": "int_ph0ne00000",
            "type": "osc_control",
            "config": {"name": "Phone"},
            "data": {
                "mappings": [
                    {
                        "id": OFF_MESSAGE,
                        "message": "/off",
                        "action": {"type": "lights_off"},
                    }
                ]
            },
        },
    ],
}


@pytest.fixture
async def v2_ledfx(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> AsyncIterator[MagicMock]:
    """dj bird runs a rainbow, for a while in the place of a color, and is
    being calibrated. It is in a set of pads where one is on. empty remembers a
    color. A playlist plays. A migration left a report. The user has one
    picture."""
    pictures, built_in = tmp_path / "assets", tmp_path / "built_in"
    pictures.mkdir()
    built_in.mkdir()
    (pictures / "bird.png").write_bytes(png())
    monkeypatch.setattr("ledfx.assets.BUILTIN_ASSETS_DIRECTORY", str(built_in))
    monkeypatch.setattr("ledfx.sendspin.SENDSPIN_AVAILABLE", True)
    monkeypatch.setenv("IS_RELEASE", "true")
    monkeypatch.setattr("ledfx.updates._latest_release", lambda: NEW_RELEASE)
    list_devices(monkeypatch, {0: "ALSA: Mic", 1: "ALSA: Line"})
    async with core_on_a_fake_network(monkeypatch, CONFIG) as core:
        core.config_dir = str(tmp_path)
        core.assets = Assets(core)
        core.audio_service.source.measured_volume.return_value = None
        core.audio_service.source.find_chosen_by.return_value = None
        core.now_playing = NowPlayingService(core)
        core.scenes = SceneManager(core)
        core.derived_changes = DerivedChanges(core)
        core.playlists = PlaylistManager(core)
        core.found.note("wled", Seen("aabbccddeeff", "Kitchen", "192.0.2.2", {}))
        core.silence_scene = SilenceSceneController(core)
        core.venues = VenueManager(core)
        core.integrations = IntegrationManager(core)
        core.integrations.create_from_config(core.config.integrations)
        bird = VirtualId(IDS.bird)
        add_venue(core, "ven_stage00000", "Stage", 1, 2)
        core.venues.add_virtual("ven_stage00000", bird)
        core.venues.activate_override("ven_stage00000", 0)
        assert await core.playlists.start("pls_n1ght00000")
        await asyncio.sleep(0)  # it plays its scene
        core.virtuals.set_effect(bird, "single_color", None)
        core.virtuals.set_effect(bird, "rainbow", cfg({"speed": 9.0}), fallback=600)
        core.virtuals.set_calibration(bird, True)  # a highlight needs it
        with ids_from(ListedIdSource([1])):
            await core.drafts.create(
                read_description(NOTHING),
                duration_s=60,
                virtual_id=VirtualId(IDS.matrix),
            )
        with ids_from(ListedIdSource([1])):
            core.flashes.start(OneshotParams(hold_ms=60_000), [bird])
        core.config.migration_report = write_report(
            str(tmp_path), MigrationReport(), 0, None
        )
        yield core
        await core.playlists.stop()


Shown = dict[tuple[Resource, str | None], list[object]]
# No route reads one of these, and what the list has as its id.
_ONLY_IN_A_LIST = {Resource.ASSET: "path", Resource.SONG_MOMENT: "id"}


async def _shown(client: Client) -> Shown:
    """What every GET answers, by the resource and id it shows."""
    core = core_of(client)
    ids = {
        Resource.VIRTUAL: ("{virtual_id}", core.virtuals.ids()),
        Resource.DEVICE: ("{device_id}", list(core.devices)),
        Resource.HUB: ("{hub_id}", [hub.id for hub in core.hubs.all()]),
        Resource.PRESET: ("{effect_id}", ["rainbow", "single_color", "texter2d"]),
        Resource.PLAYLIST: ("{playlist_id}", core.playlists.ids()),
        Resource.SCENE: ("{scene_id}", core.scenes.ids()),
        Resource.SENDSPIN_SERVER: ("{server_id}", list(core.sendspin_servers.all())),
        Resource.SNAPCAST_SERVER: ("{server_id}", list(core.snapcast_servers.all())),
        Resource.INTEGRATION: ("{integration_id}", list(core.integrations)),
        Resource.PAD_SET: ("{pad_set_id}", list(core.venues.list_venues())),
        Resource.JOB: ("{job_id}", list[str]()),  # test_jobs.py has its notices
        Resource.COLOR: ("{color_id}", core.palette.colors.ids()),
        Resource.GRADIENT: ("{gradient_id}", core.palette.gradients.ids()),
        Resource.EFFECT_DRAFT: ("{draft_id}", [d.id for d in core.drafts.all()]),
        Resource.EFFECT: (
            "{effect_id}",
            [entry.id for entry in core.saved_effects.entries()],
        ),
        # Only those of saved effects change.
        Resource.SCHEMA: (
            "{kind}/{type}",
            [f"effect/{entry.id}" for entry in core.saved_effects.entries()],
        ),
    }
    shown: Shown = {}
    for path, resource in SHOWS.items():
        if resource in _ONLY_IN_A_LIST:
            for item in cast(list[Json], await _answer(client, path)):
                shown[resource, str(item[_ONLY_IN_A_LIST[resource]])] = [item]
            continue
        if resource not in ids:  # there is only one
            answer = await _answer(client, path)
            _drop_what_has_no_notice(resource, answer)
            shown[resource, None] = [answer]
            continue
        parameter, all_ids = ids[resource]
        if parameter in path:
            for id in all_ids:
                of_this_one = path.replace(parameter, quote(id))
                for each in _of_each_part(core, id, of_this_one):
                    answer = await _answer(client, each)
                    _drop_what_has_no_notice(resource, answer)
                    shown.setdefault((resource, id), []).append(answer)
    return shown


def _of_each_part(core: MagicMock, virtual_id: str, path: str) -> list[str]:
    """path, or if it is that of a part, those of all that the running effect can
    have."""
    if "{part}" not in path:
        return [path]
    effect = core.virtuals.get_or_raise(VirtualId(virtual_id)).running_effect
    return [path.replace("{part}", name) for name in (effect.PARTS if effect else ())]


async def _answer(client: Client, path: str) -> Json:
    assert "{" not in path, "nothing is read there"
    response = await client.get(f"/api/v2{path}")
    if response.status == 404:  # its problem names the request
        return {"status": 404}
    assert response.ok, await response.text()
    answer: Json = await response.json()  # a list has no key that is read here
    return answer


@pytest.mark.parametrize("operation", CALLS)
async def test_a_change_is_said(v2_client: Client, operation: str) -> None:
    core = core_of(v2_client)
    call = CALLS[operation]
    before = await _shown(v2_client)
    await asyncio.sleep(0)
    said: list[ResourceNotice] = []

    def listen(event: Event) -> None:
        said.extend(n for n in notices_of(event) if n.resource in SHOWS.values())

    for event_type in event_types_about(Resource):
        core.events.add_listener(listen, event_type)
    core.derived_changes.watch(Resource)

    method = operation.partition(" ")[0]
    url = f"/api/v2{call.path}"
    if call.form is not None:
        response = await v2_client.request(method, url, data=call.form())
    else:
        response = await v2_client.request(method, url, json=call.body)
    assert response.ok, await response.text()
    await asyncio.sleep(0.01)  # let the listeners run

    after = await _shown(v2_client)
    await asyncio.sleep(0)  # what reading it told
    changed = {key for key in before | after if before.get(key) != after.get(key)}
    named = {(notice.resource, notice.id) for notice in said}
    silent = {
        key for key in changed if key not in named and (key[0], None) not in named
    }
    assert not silent
    assert bool(changed) is (operation not in SHOW_NO_CHANGE)
    gone = {
        (notice.resource, notice.id) for notice in said if notice.change == "removed"
    }
    assert gone == set(before) - set(after)


@pytest.mark.parametrize(
    ("path", "resource"),
    [
        ("/scenes", Resource.SCENE),
        ("/scenes/scn_party00000", Resource.SCENE),
        ("/devices", Resource.DEVICE),
        (f"/devices/{IDS.strip}", Resource.DEVICE),
        ("/pad-sets", Resource.PAD_SET),
        ("/pad-sets/ven_stage00000", Resource.PAD_SET),
        (f"/virtuals/{IDS.bird}/presets", Resource.PRESET),
        ("/integrations", Resource.INTEGRATION),
        ("/integrations/int_desk000000", Resource.INTEGRATION),
    ],
)
async def test_a_change_after_a_read_is_one_from_what_it_showed(
    v2_client: Client, path: str, resource: Resource
) -> None:
    core = core_of(v2_client)
    with patch.object(core.derived_changes, "look_at") as look_at:
        assert (await v2_client.get(f"/api/v2{path}")).ok
    look_at.assert_called_once_with(resource)
