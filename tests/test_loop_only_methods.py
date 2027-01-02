"""Who may change LedFx's state: the event loop's thread.

Every public method of the classes below either starts with
assert_loop_thread, or is listed here with the threads it is safe on. A new
method belongs to one of the two.
"""

import ast
import asyncio
import inspect
import sys
import textwrap

import pytest

from ledfx.assets import Assets
from ledfx.configuration.store import ConfigStore
from ledfx.controls.controls import Controls
from ledfx.devices import DeviceManager
from ledfx.drafts import Drafts
from ledfx.flashes import Flashes
from ledfx.hubs import HubManager
from ledfx.integrations import IntegrationManager
from ledfx.integrations.dmx_input import DMXInput
from ledfx.integrations.osc_control import OSCControl
from ledfx.network_audio_servers import NetworkAudioServers
from ledfx.nowplaying.service import NowPlayingService
from ledfx.palette import Palette, PaletteEntries
from ledfx.playlists import PlaylistManager
from ledfx.preset_manager import PresetManager
from ledfx.saved_effects import SavedEffects
from ledfx.scenes import SceneManager
from ledfx.sendspin_servers import SendspinServers
from ledfx.settings import Settings
from ledfx.snapcast_servers import SnapcastServers
from ledfx.temporary_effects import TemporaryEffects
from ledfx.utils import RegistryLoader
from ledfx.venues import VenueManager
from ledfx.virtuals import Virtual, VirtualManager
from tests.test_utilities.fake_ledfx import fake_ledfx

# These only read, except where a comment says why they are safe.
NOT_LOOP_ONLY: dict[type, set[str]] = {
    Assets: set(),
    ConfigStore: {
        # Before the loop runs, or after it has stopped.
        "attach_loop",
        "load",
        # Hands itself to the loop.
        "request_save",
        # Copies a file, and changes nothing here.
        "backup",
        "device_entry",
        "devices_of_quarantined_virtuals",
        "serialise",
        "virtual_entry",
    },
    DeviceManager: {
        "check_name",
        "check_shared_address",
        "destinations_of",
        "devices_at",
        "enum_source",
        "first_free_name",
        "generate_device_ip_tests",
        "get_or_raise",
        "ids",
        "is_ddp_destination_separated",
        "is_general_port_separated",
        "is_hue_group_separated",
        "is_kept_dark",
        "is_openrgb_id_separated",
        "is_osc_port_path_separated",
        "is_universe_separated",
        "is_wled_duplicate",
        "mac_address_of_stored",
        "names",
        "not_loaded",
        "registered_device_at",
        "run_device_ip_tests",
        "why_not_loaded",
    },
    # DMXInput.with_ids is a class method that changes nothing.
    DMXInput: {
        "entries_for_virtual",
        "get_live_dmx",
        "get_mappings",
        "hears_nodes",
        "mapped_ids",
        "stored_mapping",
        "stored_mappings",
        "with_ids",
    },
    Controls: {
        "dmx_channels",
        "get_or_raise",
        "is_finding",
        "is_set_up",
        "is_working",
        "mappings",
        "moved_by_dmx",
        "naming_scene",
        "naming_virtuals",
        "results",
        "state",
    },
    OSCControl: {
        "live",
        # Its own tasks on the loop call these.
        "read_tcp",
        "read_udp",
        "take",
    },
    HubManager: set(),
    IntegrationManager: {
        "entries_for_scene",
        "entries_for_virtuals",
        "get_of_type",
        "get_or_raise",
        "loaded_of_type",
        "not_loaded",
        "using_devices",
    },
    NowPlayingService: {
        "album_gradient_enabled",
        "get_current",
        # For a worker thread: it changes nothing until publish_artwork.
        "prepare_artwork",
        # For the drawing thread: it reads what is replaced as a whole.
        "with_song",
    },
    Palette: {
        "colors_to_cycle_through",
        "drawn",
        "plain_settings",
        "value_of",
        "with_ids_kept",
    },
    PaletteEntries: {
        "ensure_not_built_in",
        "entries",
        "enum_source",
        "get",
        "get_or_raise",
        "ids",
        "in_use",
        "in_use_by_name",
        "is_users_own",
        "named",
        "usage",
        "values_by_name",
    },
    PlaylistManager: {
        "enum_source",
        "get_or_raise",
        "get_playlist",
        "ids",
        "items_without_scene",
        "list_playlists",
        "log_name",
        "missing_scene_ids",
        "player",
        "recovery_checkpoint",
    },
    PresetManager: {
        # Remembers its answer, which any thread works out alike.
        "drawn",
        "ensure_effect_type",
        "ensure_not_builtin",
        "every_setting",
        "find",
        "get_or_raise",
        "id_of_name",
        "look",
        "matching",
        "matching_parts",
        "matching_running_effect",
        "is_shown_by",
        "parts_made_of",
        "presets_of",
        "resolve",
        "using",
        "using_type",
    },
    RegistryLoader: {
        # While LedFx starts.
        "discover_modules",
        "import_registry",
        "classes",
        "get",
        "get_class",
        "knows",
        "types",
        "validate_leniently",
        "values",
    },
    Drafts: {
        "all",
        "get_or_raise",
        "on_light",
    },
    Flashes: set(),
    SavedEffects: {
        "entries",
        "get_or_raise",
        "own_or_raise",
        "using",
    },
    SceneManager: {
        # ConfigStore.request_save.
        "save_to_config",
        "active_ids",
        "current_look",
        "enum_source",
        "get",
        "get_or_raise",
        "id_of_name",
        "id_of_typed",
        "ids",
        "is_active",
        "last_activated",
        "log_name",
        "names",
        "names_by_id",
        "naming",
        "plan_removal",
        "settings_started_by",
        "snapshot_virtuals",
        # Remembers its answer, which any thread works out alike.
        "started_effect",
        "using",
        "using_type",
        "values",
    },
    NetworkAudioServers: {"all", "get_or_raise"},
    SendspinServers: {"all", "id_of_url"},
    Settings: {"export"},
    SnapcastServers: {"all"},
    TemporaryEffects: set(),
    VenueManager: {
        "active_pad",
        "get_or_raise",
        "holding",
        "is_paused",
        "keep_dmx_off",
        "list_venues",
        "may_dmx_clear",
        "pad_or_raise",
        "shown_on",
    },
    Virtual: {
        # The thread that draws sets it, whole.
        "assembled_frame",
        # The render thread's: they draw and send a frame.
        "assemble_frame",
        "flush",
        "render_calibration",
        "draw_frame",
        "get_effects_config",
        "is_dmx_paused",
        "last_parts",
        "shown_effects",
        "shown_frame",
        "shown_part",
        "validate_segment",
    },
    VirtualManager: {
        "check_name",
        "check_name_for_device",
        "effect_history",
        "effect_with_part",
        "ensure_known",
        "enum_source",
        "get",
        "get_or_raise",
        "ids",
        "is_config_read_only",
        "lasting_effect",
        "log_name",
        "names",
        "on_device",
        "own_virtual",
        "part_virtual",
        "paused_by",
        "plan_device_removal",
        "plan_removal",
        "plan_removal_of_devices",
        "references_to",
        "running",
        "running_effect",
        "running_effect_as_stored",
        "running_in_the_way_of",
        "using",
        "values",
        # TemporaryEffects.will_run has the guard.
        "will_run",
    },
}


def public_methods(cls: type) -> list[ast.FunctionDef]:
    """The class's own, and the setters of its properties. Coroutines run on the
    loop anyway."""
    (class_def,) = ast.parse(textwrap.dedent(inspect.getsource(cls))).body
    assert isinstance(class_def, ast.ClassDef)
    return [
        statement
        for statement in class_def.body
        if isinstance(statement, ast.FunctionDef)
        and not statement.name.startswith("_")
        and not only_reads_a_property(statement)
    ]


def only_reads_a_property(method: ast.FunctionDef) -> bool:
    names = [ast.unparse(decorator) for decorator in method.decorator_list]
    return any(name.endswith("property") for name in names)


def starts_with_the_guard(method: ast.FunctionDef) -> bool:
    body = method.body
    if ast.get_docstring(method) is not None:
        body = body[1:]
    return bool(body) and ast.unparse(body[0]).startswith("assert_loop_thread(")


@pytest.mark.parametrize("cls", NOT_LOOP_ONLY, ids=lambda cls: cls.__name__)
def test_public_methods_are_loop_only_or_listed(cls: type) -> None:
    unguarded = {
        method.name
        for method in public_methods(cls)
        if not starts_with_the_guard(method)
    }
    assert unguarded == NOT_LOOP_ONLY[cls]


async def test_a_virtual_may_be_forgotten_on_any_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Python deletes it on the thread that lets go of it last."""
    core = fake_ledfx()
    core.loop = asyncio.get_running_loop()
    virtual = object.__new__(Virtual)
    virtual._ledfx = core
    virtual._active = False
    held = [virtual]
    del virtual
    ignored_errors: list[sys.UnraisableHookArgs] = []
    monkeypatch.setattr(sys, "unraisablehook", ignored_errors.append)

    await asyncio.to_thread(held.clear)

    assert ignored_errors == []
