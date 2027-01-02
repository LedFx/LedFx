"""A MagicMock LedFx core backed by a real typed config and a mocked store."""

from collections.abc import Mapping
from functools import partial
from pathlib import Path
from unittest.mock import MagicMock, patch

from ledfx.assets import AssetWork
from ledfx.audio_service import AudioService
from ledfx.client_log import ClientLog
from ledfx.configuration.migration_report import MigrationReports
from ledfx.configuration.models import LedFxConfig
from ledfx.configuration.store import ConfigStore
from ledfx.controls.controls import Controls
from ledfx.drawing import Drawing
from ledfx.effects import Effect
from ledfx.effects.audio import AudioAnalysisSource
from ledfx.found import FoundList
from ledfx.hubs import HubManager
from ledfx.hue_discovery import HUE_SERVICE
from ledfx.lifx_discovery import LIFX_SERVICE
from ledfx.mdns import Mdns
from ledfx.mqtt_discovery import BROKER_SERVICE, HOME_ASSISTANT_SERVICE
from ledfx.music_assistant_discovery import MUSIC_ASSISTANT_SERVICE
from ledfx.nanoleaf_discovery import NANOLEAF_SERVICE
from ledfx.palette import Palette
from ledfx.preview import CoreDeviceFrames
from ledfx.sendspin.discovery import SENDSPIN_SERVICE
from ledfx.sendspin_servers import SendspinServers
from ledfx.settings import Settings
from ledfx.snapcast_servers import SnapcastServers
from ledfx.song_moments import SongMoments
from ledfx.updates import Updates
from ledfx.wled_discovery import WLED_SERVICE

MDNS_SERVICE_TYPES = (
    WLED_SERVICE,
    HUE_SERVICE,
    LIFX_SERVICE,
    NANOLEAF_SERVICE,
    SENDSPIN_SERVICE,
    BROKER_SERVICE,
    HOME_ASSISTANT_SERVICE,
    MUSIC_ASSISTANT_SERVICE,
)


def _is_listed(ledfx: MagicMock, type_id: str) -> bool:
    return type_id in ledfx.effects.types()


def _as_stored(_type_id: str, settings: Mapping[str, object]) -> Mapping[str, object]:
    return settings


def fake_ledfx(config: dict[str, object] | None = None) -> MagicMock:
    ledfx = MagicMock()
    # The event loop is not running, as at startup: loop-only guards (see
    # ledfx/loop_thread.py) do nothing, and nothing scheduled on it runs.
    ledfx.loop.is_running.return_value = False
    ledfx.stopping = False
    ledfx.offline_mode = False
    ledfx.http.base_url = "http://127.0.0.1:8888"
    ledfx.hosts = ["127.0.0.1"]
    ledfx.silence_scene = None
    ledfx.virtuals.paused = False
    # The real drawing threads: a virtual that is activated draws, as in
    # LedFx (tests that want no frames patch Virtual.draw_frame).
    ledfx.drawing = Drawing()
    # Nobody watches a draft: with an answer that is a mock, it would be drawn.
    ledfx.preview_sampler.fps_wanted.return_value = None
    ledfx.preview_sampler.wants_draft.return_value = False
    ledfx.events.count_listeners.return_value = 0
    ledfx.config_store = MagicMock(spec=ConfigStore)
    ledfx.config_store.data = LedFxConfig.model_validate(config or {})
    ledfx.config = ledfx.config_store.data
    ledfx.config_store.quarantine_failed = False
    ledfx.config_store.on_defaults = False
    ledfx.config_store.replaced = False
    # Not in safe mode; set config_store.error to enter it. Mock classes are
    # per instance, so the real read_only property reads this mock's error.
    ledfx.config_store.error = None
    ledfx.config_store.told = None
    ledfx.config_store.not_saved = None
    type(ledfx.config_store).read_only = ConfigStore.read_only
    # The real lookups, reading the mocked store's real data.
    ledfx.config_store.virtual_entry.side_effect = partial(
        ConfigStore.virtual_entry, ledfx.config_store
    )
    ledfx.config_store.device_entry.side_effect = partial(
        ConfigStore.device_entry, ledfx.config_store
    )
    ledfx.config_store.serialise.side_effect = partial(
        ConfigStore.serialise, ledfx.config_store
    )
    # The real adds: they append to the real data, and call the mocked
    # request_save.
    ledfx.config_store.add_device.side_effect = partial(
        ConfigStore.add_device, ledfx.config_store
    )
    ledfx.config_store.store_device_settings.side_effect = partial(
        ConfigStore.store_device_settings, ledfx.config_store
    )
    ledfx.config_store.remove_device.side_effect = partial(
        ConfigStore.remove_device, ledfx.config_store
    )
    ledfx.config_store.drop_unused_hubs.side_effect = partial(
        ConfigStore.drop_unused_hubs, ledfx.config_store
    )
    ledfx.config_store.add_virtual.side_effect = partial(
        ConfigStore.add_virtual, ledfx.config_store
    )
    # The real transaction over the real data: a failed one restores the
    # entries it names and requests no save; a successful one calls the
    # mocked request_save once.
    ledfx.config_store._open_transaction = None
    # No loop attached, as at startup: the loop-only guard does nothing.
    ledfx.config_store._loop = None
    ledfx.config_store.transaction.side_effect = partial(
        ConfigStore.transaction, ledfx.config_store
    )
    # The real audio service, with no source until a test gives it one
    # (give_audio_source) or something subscribes.
    ledfx.audio_service = AudioService(ledfx)
    ledfx.settings = Settings(ledfx)
    ledfx.hubs = HubManager(ledfx)
    ledfx.palette = Palette(ledfx)
    # No saved effects. install_virtuals (virtuals_core) puts the real registry
    # and the real SavedEffects in place.
    ledfx.effects.saved_types.return_value = dict[str, type[Effect]]()
    # With no saved effect, what is known is what types() has.
    ledfx.effects.knows.side_effect = partial(_is_listed, ledfx)
    ledfx.effects.lights_can_run.side_effect = partial(_is_listed, ledfx)
    ledfx.effects.fitting.side_effect = _as_stored
    ledfx.effects.saved_type.return_value = None
    ledfx.migration_reports = MigrationReports(ledfx)
    ledfx.client_log = ClientLog()
    ledfx.mdns = Mdns(MDNS_SERVICE_TYPES)
    ledfx.found = FoundList(ledfx)
    ledfx.sendspin_servers = SendspinServers(ledfx)
    ledfx.snapcast_servers = SnapcastServers(ledfx)
    _load_no_servers(ledfx)
    ledfx.asset_work = AssetWork()
    ledfx.song_moments = SongMoments(ledfx)
    ledfx.controls = Controls(ledfx)
    ledfx.updates = Updates(ledfx)
    return ledfx


def _stored_config(core: MagicMock) -> LedFxConfig:
    return core.config_store.data


def give_real_store(core: MagicMock, config_dir: Path) -> ConfigStore:
    """Give a fake_ledfx() core a real store on disk, with a new config.json.
    core.config is then the store's data, as LedFxCore's is: an import
    replaces it."""
    core.config_store = ConfigStore.load(str(config_dir))
    type(core).config = property(_stored_config)
    return core.config_store


def give_audio_source(ledfx: MagicMock, source: AudioAnalysisSource) -> None:
    """Make source the audio service's source: the service starts it as an
    audio effect's subscribe would, with source standing in for the
    AudioAnalysisSource it creates (a real one opens a PortAudio stream).
    Once per service: the service keeps its source for good."""
    with patch("ledfx.audio_service.AudioAnalysisSource", return_value=source):
        ledfx.audio_service.start_source()


def core_device_frames(ledfx: MagicMock) -> CoreDeviceFrames:
    """The DeviceFrames a core hands its VirtualManager: its preview sampler
    and its event bus."""
    return CoreDeviceFrames(ledfx.preview_sampler, ledfx.events)


def _load_no_servers(ledfx: MagicMock) -> None:
    """What they load is listed for the whole process, so for the next test too."""
    ledfx.sendspin_servers.load = MagicMock()
    ledfx.snapcast_servers.load = MagicMock()
