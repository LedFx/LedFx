"""What of the v1 API the v2 API covers: the one list behind the guard
(test_v1_coverage.py) and the tables in docs/api_v2.md.

COVERAGE names every operation (method and path) the v1 API serves, and the v2
operations that replace it, built or planned. Whether v2 covers it is read from
the v2 routers, so adding a route to v2 is what takes an operation off the
missing list. The plan is https://github.com/LedFx/LedFx/issues/2370.

After a change, write the tables again:
    uv run python -m tests.api_v2.v1_coverage
"""

from collections.abc import Mapping
from dataclasses import dataclass

from ledfx.api.v2.core.router import discover_routers
from tests.api_v2.docs_sections import DOC, with_section

START = "<!-- v1 coverage: start. Written by python -m tests.api_v2.v1_coverage -->"
END = "<!-- v1 coverage: end -->"

# How many v1 operations v2 does not cover yet. It may only go down: v1 is
# frozen, so a new v1 operation that v2 lacks is a mistake. The exceptions,
# decided by the project owner, are operations of contributors' pull requests
# that their web interface uses: the 7 of the venues (#1838), the 3 of the
# DMX input (#1839) and the 3 that pause it (#1840).
MISSING = 1


@dataclass(frozen=True)
class ReplacedBy:
    """The v2 operations that together do what the v1 operation does. Some may
    not be built yet; then the v1 operation is still missing in v2.

    Name one for every action of the v1 operation: a handler that creates and
    updates needs both. How v2 does an action may differ on purpose, and that is
    not listed: v1 starts an effect with random settings and a fallback in one
    call; in v2 a client that wants both picks the settings itself."""

    operations: tuple[str, ...]
    # What they do not do yet, although all of them are built.
    lacks: str = ""
    # What they do not do on purpose, and why.
    leaves_out: str = ""


@dataclass(frozen=True)
class NotCarriedOver:
    """v2 leaves the operation out on purpose."""

    reason: str


def by(*operations: str, lacks: str = "", leaves_out: str = "") -> ReplacedBy:
    return ReplacedBy(operations, lacks, leaves_out)


_V1_SETTINGS = (
    "`wled_preferences`, which LedFx stores and nothing reads, and the settings of"
    " v1's previews: `transmission_mode`, `visualisation_fps`,"
    " `visualisation_maxlen` and `ui_brightness_boost`"
)
_TOOL_NAMES = "It only lists tool names, and in v2 each tool is a path of its own"

COVERAGE: Mapping[str, ReplacedBy | NotCarriedOver] = {
    # Virtuals
    "GET /api/virtuals": by("GET /virtuals", "GET /system"),
    "POST /api/virtuals": by("POST /virtuals", "PATCH /virtuals/{virtual_id}"),
    "PUT /api/virtuals": by("PATCH /system"),
    "GET /api/virtuals/{virtual_id}": by("GET /virtuals/{virtual_id}"),
    "PUT /api/virtuals/{virtual_id}": by("PATCH /virtuals/{virtual_id}"),
    "POST /api/virtuals/{virtual_id}": by("PATCH /virtuals/{virtual_id}"),
    "DELETE /api/virtuals/{virtual_id}": by("DELETE /virtuals/{virtual_id}"),
    "GET /api/virtuals/{virtual_id}/effects": by(
        "GET /virtuals/{virtual_id}/effect", "GET /virtuals/{virtual_id}/effect-history"
    ),
    "PUT /api/virtuals/{virtual_id}/effects": by(
        "PATCH /virtuals/{virtual_id}/effect",
        "PUT /virtuals/{virtual_id}/effect",
        "POST /virtuals/{virtual_id}/effect/randomize",
        "POST /virtuals/{virtual_id}/effect/reset",
    ),
    "POST /api/virtuals/{virtual_id}/effects": by(
        "PUT /virtuals/{virtual_id}/effect",
        "POST /virtuals/{virtual_id}/effect/randomize",
    ),
    "DELETE /api/virtuals/{virtual_id}/effects": by(
        "DELETE /virtuals/{virtual_id}/effect"
    ),
    "POST /api/virtuals/{virtual_id}/effects/delete": by(
        "DELETE /virtuals/{virtual_id}/effect-history/{effect_id}"
    ),
    "GET /api/virtuals/{virtual_id}/fallback": by(
        "POST /virtuals/{virtual_id}/restore-effect"
    ),
    "PUT /api/virtuals/{virtual_id}/dmx_pause": by("PATCH /virtuals/{virtual_id}"),
    "GET /api/effects": NotCarriedOver(
        "`GET /virtuals` shows the effect that each virtual runs"
    ),
    "PUT /api/effects": by(
        "POST /virtuals/clear-effects",
        "POST /virtuals/apply-config",
        "POST /virtuals/set-effect",
    ),
    "GET /api/virtuals_tools": NotCarriedOver(_TOOL_NAMES),
    "PUT /api/virtuals_tools": by("POST /virtuals/force-color", "DELETE /flashes"),
    "POST /api/virtuals_tools": by("POST /flashes"),
    "GET /api/virtuals_tools/{virtual_id}": NotCarriedOver(_TOOL_NAMES),
    "PUT /api/virtuals_tools/{virtual_id}": by(
        "POST /virtuals/{virtual_id}/force-color",
        "PUT /virtuals/{virtual_id}/calibration",
        "DELETE /virtuals/{virtual_id}/calibration",
        "PUT /virtuals/{virtual_id}/highlight",
        "DELETE /virtuals/{virtual_id}/highlight",
        "DELETE /flashes/{flash_id}",
        "POST /virtuals/{virtual_id}/copy-effect",
        leaves_out="Ending all flashes of one virtual. In v2 each flash has an id, and"
        " ends by that",
    ),
    "POST /api/virtuals_tools/{virtual_id}": by("POST /flashes"),
    # Devices
    "GET /api/devices": by("GET /devices"),
    "POST /api/devices": by("POST /devices"),
    "GET /api/devices/{device_id}": by("GET /devices/{device_id}"),
    "PUT /api/devices/{device_id}": by("PATCH /devices/{device_id}"),
    "POST /api/devices/{device_id}": by("POST /devices/{device_id}/activate"),
    "DELETE /api/devices/{device_id}": by("DELETE /devices/{device_id}"),
    "GET /api/ping/{device_id}": by("POST /devices/{device_id}/ping"),
    # Presets
    "GET /api/effects/{effect_id}/presets": by("GET /effects/{effect_id}/presets"),
    "PUT /api/effects/{effect_id}/presets": by(
        "PATCH /effects/{effect_id}/presets/{preset_id}"
    ),
    "DELETE /api/effects/{effect_id}/presets": by(
        "DELETE /effects/{effect_id}/presets/{preset_id}"
    ),
    "DELETE /api/effects/{effect_id}/presets/{preset_id}": by(
        "DELETE /effects/{effect_id}/presets/{preset_id}"
    ),
    "GET /api/virtuals/{virtual_id}/presets": by("GET /virtuals/{virtual_id}/presets"),
    "PUT /api/virtuals/{virtual_id}/presets": by(
        "POST /virtuals/{virtual_id}/apply-preset"
    ),
    "POST /api/virtuals/{virtual_id}/presets": by(
        "POST /virtuals/{virtual_id}/save-preset"
    ),
    "DELETE /api/virtuals/{virtual_id}/presets": NotCarriedOver(
        "It deletes no preset: it clears the effect, as "
        "`DELETE /virtuals/{virtual_id}/effect` does"
    ),
    # Scenes
    "GET /api/scenes": by("GET /scenes"),
    "PUT /api/scenes": by(
        "PATCH /scenes/{scene_id}",
        "POST /scenes/{scene_id}/activate",
        "POST /scenes/{scene_id}/deactivate",
        leaves_out="Activating a scene after a delay. Only the web page asks "
        "for it, to start a scene at a second of a song, and the scene still comes "
        "when the song is paused or skipped. A client that wants a delay waits and "
        "then activates",
    ),
    "POST /api/scenes": by(
        "POST /scenes", "PATCH /scenes/{scene_id}", "POST /scenes/{scene_id}/snapshot"
    ),
    "DELETE /api/scenes": by("DELETE /scenes/{scene_id}"),
    "GET /api/scenes/{scene_id}": by("GET /scenes/{scene_id}"),
    "DELETE /api/scenes/{scene_id}": by("DELETE /scenes/{scene_id}"),
    # Playlists
    "GET /api/playlists": by("GET /playlists"),
    "PUT /api/playlists": by(
        "POST /playlists/{playlist_id}/start",
        "GET /playlist-player",
        "PATCH /playlist-player",
        "POST /playlist-player/stop",
        "POST /playlist-player/next",
        "POST /playlist-player/previous",
    ),
    "POST /api/playlists": by("POST /playlists", "PATCH /playlists/{playlist_id}"),
    "DELETE /api/playlists": by("DELETE /playlists/{playlist_id}"),
    "GET /api/playlists/{id}": by("GET /playlists/{playlist_id}"),
    "DELETE /api/playlists/{id}": by("DELETE /playlists/{playlist_id}"),
    # Venues: pad sets in v2
    "GET /api/venues": by("GET /pad-sets"),
    "POST /api/venues": by("POST /pad-sets"),
    "GET /api/venues/{venue_id}": by("GET /pad-sets/{pad_set_id}"),
    "PUT /api/venues/{venue_id}": by("PATCH /pad-sets/{pad_set_id}"),
    "DELETE /api/venues/{venue_id}": by("DELETE /pad-sets/{pad_set_id}"),
    "POST /api/venues/{venue_id}/override": by("PUT /pad-sets/{pad_set_id}/active-pad"),
    "DELETE /api/venues/{venue_id}/override": by(
        "DELETE /pad-sets/{pad_set_id}/active-pad"
    ),
    "PUT /api/venues/{venue_id}/pause": by("PATCH /pad-sets/{pad_set_id}"),
    # Colours and gradients
    "GET /api/colors": by("GET /colors", "GET /gradients"),
    "POST /api/colors": by(
        "POST /colors",
        "PATCH /colors/{color_id}",
        "POST /gradients",
        "PATCH /gradients/{gradient_id}",
    ),
    "DELETE /api/colors": by(
        "DELETE /colors/{color_id}", "DELETE /gradients/{gradient_id}"
    ),
    "DELETE /api/colors/{color_id}": by(
        "DELETE /colors/{color_id}", "DELETE /gradients/{gradient_id}"
    ),
    # Config and audio. An import and a reset restart LedFx by themselves, in v1
    # and v2. After a change v1 does too; v2 leaves that to the client.
    "GET /api/config": by(
        "GET /config",
        "GET /now-playing",
        "GET /config/export",
        leaves_out=_V1_SETTINGS,
    ),
    "PUT /api/config": by(
        "PATCH /config",
        "PATCH /now-playing",
        "POST /system/restart",
        leaves_out=_V1_SETTINGS,
    ),
    "POST /api/config": by("POST /config/import"),
    "DELETE /api/config": by("POST /config/reset"),
    "GET /api/audio/devices": by("GET /audio/devices"),
    "PUT /api/audio/devices": by("PATCH /config"),
    # Schemas
    "GET /api/schema": NotCarriedOver(
        "The old schema format; `GET /api/schemas` replaced it in v1 already"
    ),
    "GET /api/schemas": by("GET /schemas"),
    "GET /api/schemas/{kind}": by("GET /schemas/{kind}"),
    # Integrations
    "GET /api/integrations": by("GET /integrations"),
    "PUT /api/integrations": by("PATCH /integrations/{integration_id}"),
    "POST /api/integrations": by(
        "POST /integrations", "PATCH /integrations/{integration_id}"
    ),
    "DELETE /api/integrations": by("DELETE /integrations/{integration_id}"),
    "GET /api/integrations/spotify/{integration_id}": by(
        "GET /integrations/{integration_id}/triggers"
    ),
    "PUT /api/integrations/spotify/{integration_id}": by(
        "PATCH /integrations/{integration_id}/triggers/{trigger_id}"
    ),
    "POST /api/integrations/spotify/{integration_id}": by(
        "POST /integrations/{integration_id}/triggers"
    ),
    "DELETE /api/integrations/spotify/{integration_id}": by(
        "DELETE /integrations/{integration_id}/triggers/{trigger_id}"
    ),
    "GET /api/integrations/qlc/{integration_id}": by(
        "GET /integrations/{integration_id}/listeners",
        "GET /integrations/{integration_id}/widgets",
        "GET /integrations/{integration_id}/event-types",
    ),
    "PUT /api/integrations/qlc/{integration_id}": by(
        "PATCH /integrations/{integration_id}/listeners/{listener_id}"
    ),
    "POST /api/integrations/qlc/{integration_id}": by(
        "POST /integrations/{integration_id}/listeners",
        "PATCH /integrations/{integration_id}/listeners/{listener_id}",
    ),
    "DELETE /api/integrations/qlc/{integration_id}": by(
        "DELETE /integrations/{integration_id}/listeners/{listener_id}"
    ),
    "GET /api/integrations/dmx_input/{integration_id}": by(
        "GET /integrations/{integration_id}/mappings",
        "GET /integrations/{integration_id}/dmx",
    ),
    "POST /api/integrations/dmx_input/{integration_id}": by(
        "POST /integrations/{integration_id}/mappings",
        "PATCH /integrations/{integration_id}/mappings/{mapping_id}",
        "PUT /integrations/{integration_id}/mappings/{mapping_id}",
    ),
    "DELETE /api/integrations/dmx_input/{integration_id}": by(
        "DELETE /integrations/{integration_id}/mappings/{mapping_id}"
    ),
    "PUT /api/integrations/dmx_input/{integration_id}/pause": by(
        "PATCH /integrations/{integration_id}"
    ),
    # Images and assets
    "GET /api/assets": by("GET /assets"),
    "POST /api/assets": by("POST /assets"),
    "DELETE /api/assets": by("DELETE /assets"),
    "GET /api/assets_fixed": by("GET /assets"),
    "GET /api/assets/download": by("GET /images/content"),
    "POST /api/assets/download": NotCarriedOver("The same as its GET"),
    "GET /api/assets/thumbnail": by("GET /images/thumbnail"),
    "POST /api/assets/thumbnail": NotCarriedOver("The same as its GET"),
    "POST /api/get_gif_frames": by("GET /images/frames"),
    "GET /api/cache/images": by("GET /image-cache"),
    "DELETE /api/cache/images": by("DELETE /image-cache"),
    "POST /api/cache/images/refresh": by("POST /image-cache/refresh"),
    # Discovery. Finding never adds in v2; v1's find_devices always does, and
    # its find_lifx can. find_devices also takes the icons that the devices it
    # adds get by name (name_to_icon): v2 leaves the icon to the client.
    "GET /api/find_devices": by("POST /discovery/wled", "POST /devices"),
    "POST /api/find_devices": by("POST /discovery/wled", "POST /devices"),
    "GET /api/find_lifx": by("POST /discovery/lifx", "POST /devices"),
    # What is at one address: a LIFX device added by its address alone is asked.
    "POST /api/find_lifx": by("POST /devices"),
    "GET /api/find_openrgb": by("POST /hubs", "GET /hubs/{hub_id}/available-devices"),
    "POST /api/find_openrgb": by("POST /hubs", "GET /hubs/{hub_id}/available-devices"),
    "GET /api/find_launchpad": by("POST /discovery/launchpad"),
    "GET /api/sendspin/discover": by("POST /discovery/sendspin"),
    # A Nanoleaf added without a token asks the panel for one.
    "POST /api/get_nanoleaf_token": by("POST /devices"),
    # System and app
    "GET /api/info": by("GET /system"),
    "GET /api/migration_report": by("GET /system/migration-report"),
    "POST /api/migration_report/ack": by("PATCH /system/migration-report"),
    "GET /api/check_for_updates": by("GET /system/update"),
    "POST /api/power": by("POST /system/shutdown", "POST /system/restart"),
    "PUT /api/notify": by("POST /notifications"),
    "POST /api/log": by("POST /logs"),
    "GET /api/clients": by("GET /clients"),
    "POST /api/clients": NotCarriedOver(
        "A client reaches the other clients over the websocket"
    ),
    "GET /api/comports": by("GET /serial-ports"),
    # Now playing and Sendspin servers
    "GET /api/now-playing": by("GET /now-playing"),
    "PUT /api/now-playing": by("PATCH /now-playing"),
    "GET /api/sendspin/servers": by("GET /sendspin-servers"),
    "POST /api/sendspin/servers": by("POST /sendspin-servers"),
    "PUT /api/sendspin/servers/{server_id}": by("PATCH /sendspin-servers/{server_id}"),
    "DELETE /api/sendspin/servers/{server_id}": by(
        "DELETE /sendspin-servers/{server_id}"
    ),
    # Snapcast servers
    "GET /api/snapcast/servers": by("GET /snapcast-servers"),
    "POST /api/snapcast/servers": by("POST /snapcast-servers"),
    "PUT /api/snapcast/servers/{server_id}": by("PATCH /snapcast-servers/{server_id}"),
    "DELETE /api/snapcast/servers/{server_id}": by(
        "DELETE /snapcast-servers/{server_id}"
    ),
    # Live events
    "GET /api/websocket": by(
        "GET /websocket",
        lacks="Messages between clients, "
        "and sound and visualiser frames from the browser",
    ),
    "GET /api/log": by("GET /websocket"),
}


def v2_operations() -> frozenset[str]:
    """Every operation v2 serves, as "GET /virtuals"."""
    builtins, _extensions = discover_routers()
    return frozenset(
        f"{route.method} {route.path}" for router in builtins for route in router.routes
    )


def missing(built: frozenset[str]) -> dict[str, ReplacedBy]:
    """The v1 operations that v2 does not cover, given the operations it serves."""
    return {
        operation: entry
        for operation, entry in COVERAGE.items()
        if isinstance(entry, ReplacedBy)
        and (entry.lacks or not built.issuperset(entry.operations))
    }


def _table(header: tuple[str, str], rows: list[tuple[str, str]]) -> str:
    lines = [f"| {header[0]} | {header[1]} |", "|---|---|"]
    lines += [f"| `{operation}` | {text} |" for operation, text in rows]
    return "\n".join(lines)


def _replacement(entry: ReplacedBy) -> str:
    text = ", ".join(f"`{operation}`" for operation in entry.operations)
    if entry.lacks:
        text += f". Not there yet: {entry.lacks}"
    if entry.leaves_out:
        text += f". Not carried over: {entry.leaves_out}"
    return text


def tables() -> str:
    """The coverage tables, as they stand in docs/api_v2.md."""
    not_covered = missing(v2_operations())
    planned: list[tuple[str, str]] = []
    replaced: list[tuple[str, str]] = []
    left_out: list[tuple[str, str]] = []
    for operation, entry in COVERAGE.items():
        if isinstance(entry, NotCarriedOver):
            left_out.append((operation, entry.reason))
        elif operation in not_covered:
            planned.append((operation, _replacement(entry)))
        else:
            replaced.append((operation, _replacement(entry)))
    return "\n\n".join(
        [
            "### Still v1 only",
            _table(("v1", "Planned in v2"), planned),
            "### Covered by v2",
            _table(("v1", "v2"), replaced),
            "### Not carried over",
            _table(("v1", "Why"), left_out),
        ]
    )


def with_tables(doc: str) -> str:
    """doc with the text between the markers replaced by today's tables."""
    return with_section(doc, START, END, tables())


if __name__ == "__main__":
    DOC.write_text(with_tables(DOC.read_text(encoding="utf-8")), encoding="utf-8")
