import asyncio
import gc
import logging
import signal
import sys
import uuid
import warnings
import webbrowser
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from types import FrameType
from typing import ClassVar

from audio_hotplug import create_monitor

from ledfx.api.schema import schema_models
from ledfx.assets import Assets, AssetWork
from ledfx.audio_service import AudioService
from ledfx.client_log import ClientLog
from ledfx.configuration.fields import register_enum_source
from ledfx.configuration.migration_report import MigrationReports
from ledfx.configuration.models import LedFxConfig
from ledfx.configuration.paths import get_ssl_certs
from ledfx.configuration.schema import generate_schemas
from ledfx.configuration.store import ConfigStore, backup_config_file
from ledfx.consts import PROJECT_VERSION
from ledfx.controls.controls import Controls
from ledfx.crash_reports import start_crash_reports, stop_crash_reports
from ledfx.derived_changes import DerivedChanges
from ledfx.devices import DeviceManager
from ledfx.devices.context import CoreSettings, DeviceContext
from ledfx.devices.wled_reports import WledReports
from ledfx.drafts import Drafts
from ledfx.drawing import SWITCH_INTERVAL_S, Drawing
from ledfx.effect_builder.pictures import PictureLibrary
from ledfx.effects import EffectRegistry
from ledfx.effects.audio import SENDSPIN_ONLY
from ledfx.errors import SafeMode
from ledfx.events import (
    Event,
    Events,
    LedFxShutdownEvent,
    Resource,
    ResourceChangedEvent,
)
from ledfx.flashes import Flashes
from ledfx.found import FoundList, announced_by_devices
from ledfx.frame_times import FrameTimer
from ledfx.http_manager import HttpServer
from ledfx.hubs import HubManager
from ledfx.integrations import IntegrationManager
from ledfx.log_queue import LogQueue
from ledfx.log_records import VersionText
from ledfx.loop_thread import (
    call_on_loop,
    raise_off_the_loop_in_dev_mode,
    start_on_loop,
)
from ledfx.mdns import Mdns
from ledfx.mqtt_discovery import BROKER_SERVICE, HOME_ASSISTANT_SERVICE
from ledfx.music_assistant_discovery import MUSIC_ASSISTANT_SERVICE
from ledfx.name_lookup import LedFxLoop, lookups_given_up
from ledfx.notifications import show_in_tray
from ledfx.nowplaying import NowPlayingService
from ledfx.nowplaying.providers import LocalPlayers, local_players
from ledfx.palette import Palette
from ledfx.playlists import PlaylistManager
from ledfx.power import SHUTDOWN_EXIT_CODE, UPDATE_EXIT_CODE
from ledfx.preset_manager import PresetManager
from ledfx.preview import CoreDeviceFrames, PreviewSampler
from ledfx.saved_effects import SavedEffects
from ledfx.scenes import SceneManager
from ledfx.self_update import ReadyUpdate, clear_packages, last_install
from ledfx.sendspin.discovery import SENDSPIN_SERVICE
from ledfx.sendspin_servers import SendspinServers
from ledfx.settings import Settings
from ledfx.setup_answers import (
    CHECK_FOR_UPDATES_FILE,
    CRASH_REPORTS_FILE,
    delete_answers_of_setup,
    take_answer_of_setup,
)
from ledfx.signal_handlers import InstalledSignalHandler, RunOnLoop, restore_all
from ledfx.signals import SignalWatchers
from ledfx.silence_scene import SilenceSceneController, StartupRecoveryOutcome
from ledfx.smoke_test import (
    check_license,
    check_licenses,
    check_live_beat,
    check_modules,
    check_support_package,
    check_windows_media,
)
from ledfx.snapcast_servers import SnapcastServers
from ledfx.song_moments import SongMoments
from ledfx.song_parts import SongParts
from ledfx.spectrum import Spectrum
from ledfx.tray_update import TrayUpdate
from ledfx.updates import Updates, UpdateStatus
from ledfx.utils import (
    currently_frozen,
    get_sorted_physical_ips,
    init_image_cache,
)
from ledfx.venues import VenueManager
from ledfx.virtuals import VirtualManager, stored_pixel_counts
from ledfx.web_page import check_web_page
from ledfx.wled_discovery import WLEDDiscovery

_LOGGER = logging.getLogger(__name__)

# How long a stop waits for the integrations to close their connections, once
# the devices are shut down. They begin before that. What takes longer is cut off.
INTEGRATIONS_CLOSE_SECONDS = 1.0
# How long a stop waits for the frames that are drawn at that moment.
DRAWING_STOP_SECONDS = 1.0

if currently_frozen():
    warnings.filterwarnings("ignore")


def freeze_what_stays() -> None:
    """Take everything there is now out of the garbage collector's sight.

    A full collection looks at every object it knows, and no thread runs
    meanwhile. The modules, schemas and settings of a started LedFx are
    hundreds of thousands of objects that stay until it stops: looking at
    them stopped the lights for up to 180 ms, again and again.

    An in-place restart leaves the LedFx before it, frozen, as garbage. So
    this first makes everything collectable again, and collects."""
    gc.unfreeze()
    gc.collect()
    gc.freeze()


def freeze_what_came_since() -> None:
    """The same for what was made after freeze_what_stays, but without a
    collection: the lights run by now, and it would stop them. What little
    garbage there is stays until LedFx stops or restarts."""
    gc.freeze()


# What the tray says of a look for updates that found none.
NOTHING_NEW: dict[UpdateStatus, str] = {
    "check_failed": "LedFx couldn't check for updates",
    "up_to_date": "LedFx is up to date",
    "not_a_release": "This copy of LedFx isn't a release, so there are no updates to check for",
}


class LedFxCore:
    EXIT_CODES: ClassVar[dict[int, str]] = {
        1: "LedFx encountered an error - Shutting down.",
        2: "Keyboard interrupt - Shutting down.",
        3: "Shutdown request via API or tray - Shutting down.",
        4: "Restart request via API - Restarting.",
        5: "Shutdown request via CI testing flag - Shutting down.",
        6: "Termination signal (SIGTERM) - Shutting down.",
        UPDATE_EXIT_CODE: "Update - Shutting down for the new LedFx.",
    }
    # Set once async_stop starts, so a second stop request is ignored.
    _stopping = False
    # With an icon in the tray.
    tray_update: TrayUpdate | None = None
    # What is installed once LedFx has stopped.
    ready_update: ReadyUpdate | None = None
    # The newer LedFx that the tray has told of, since the start.
    _version_told: str | None = None

    def __init__(
        self,
        config_dir,
        host=None,
        port=None,
        port_s=None,
        icon=None,
        ci_testing=False,
        clear_config=False,
        clear_effects=False,
        offline_mode=False,
        crash_reports: bool | None = None,
        check_for_updates: bool | None = None,
    ):
        """crash_reports and check_for_updates are the answers of --crash-reports
        and --check-for-updates, which are stored; None leaves the stored one."""

        _LOGGER.info("This is LedFx %s", VersionText(PROJECT_VERSION))
        self.audio_service = AudioService(self)
        self.silence_scene: SilenceSceneController | None = None
        self.icon = icon
        self.config_dir = config_dir

        if clear_config:
            _LOGGER.warning("Clearing LedFx config.")
            backup_config_file(config_dir, "DELETE", move=True)

        self.config_store = ConfigStore.load(config_dir)
        raise_off_the_loop_in_dev_mode(self.config.dev_mode)
        self.venues = VenueManager(self)
        self.migration_reports = MigrationReports(self)
        self.asset_work = AssetWork()
        if not self.config.instance_id:
            self.config.instance_id = str(uuid.uuid4())
            if not self.config_store.read_only:
                self.config_store.request_save()  # or the next start has another
        self._take_answers(crash_reports, check_for_updates)
        self.settings = Settings(self)
        self.sendspin_servers = SendspinServers(self)
        self.snapcast_servers = SnapcastServers(self)
        self.hosts = get_sorted_physical_ips()
        if clear_effects:
            _LOGGER.warning("Clearing active effects.")
            for virtual in self.config.virtuals:
                virtual.effect = None
        self.host = host if host else self.config.host
        self.port = self.config.port if port is None else port
        self.port_s = port_s if port_s else self.config.port_s
        self.ci_testing = ci_testing
        self.offline_mode = offline_mode
        self.updates = Updates(self)
        self.updates.last_install = last_install(config_dir)
        # Before anybody can ask for the next one.
        clear_packages()
        self.reconcile_crash_reports()

        self.loop: asyncio.AbstractEventLoop = LedFxLoop()
        _LOGGER.info("Using standard asyncio loop")

        self.thread_executor = ThreadPoolExecutor(thread_name_prefix="Worker")
        # Draws every light and every time-based effect. Each core has its
        # own: a frame of an older core that hangs can't draw for this one.
        self.drawing = Drawing()
        sys.setswitchinterval(SWITCH_INTERVAL_S)
        self.loop.set_default_executor(self.thread_executor)
        self.loop.set_exception_handler(self.loop_exception_handler)
        asyncio.set_event_loop(self.loop)
        self.config_store.attach_loop(self.loop)

        # Audio device monitor will be started after loop is running
        self.audio_device_monitor = None
        self._local_players: list[LocalPlayers] = []

        if self.config.debug_asyncio:
            self.loop.set_debug(True)

        # Whether the page can be opened, and whether "Open" in the tray was chosen
        # before that. Written on the loop only.
        self._page_can_be_opened = False
        self._open_ui_when_possible = False
        if self.icon:
            self.setup_icon_menu()

        self.log_queue = LogQueue(self.loop)
        self.log_queue.install()
        self.client_log = ClientLog()
        self.events = Events(self)
        if self.tray_update is not None:
            self.tray_update.follow()
        self.setup_visualisation_events()
        self.config_store.when_not_saved_changes(
            lambda: self.events.fire_event(ResourceChangedEvent(Resource.SYSTEM, None))
        )
        self.events.add_listener(
            self.handle_base_configuration_update, Event.BASE_CONFIG_UPDATE
        )
        self.http = HttpServer(
            ledfx=self, host=self.host, port=self.port, port_s=self.port_s
        )

        self.exit_code = None
        # Set by the first Ctrl-C; a second before its stop begins exits.
        self._sigint_received = False

    @property
    def config(self) -> LedFxConfig:
        """The live configuration (owned by config_store)."""
        return self.config_store.data

    def _take_answers(
        self, crash_reports: bool | None, check_for_updates: bool | None
    ) -> None:
        """Store what the user answered on the command line, or else in the setup."""
        answer_of_setup = partial(
            take_answer_of_setup,
            self.config_dir,
            can_be_stored=self.config_store.error is None,
        )
        # Both files are read in any case, so that neither counts at a later start.
        about_reports = answer_of_setup(CRASH_REPORTS_FILE)
        about_updates = answer_of_setup(CHECK_FOR_UPDATES_FILE)
        if crash_reports is None:
            crash_reports = about_reports
        if check_for_updates is None:
            check_for_updates = about_updates
        if crash_reports is None and check_for_updates is None:
            return
        if crash_reports is not None:
            self.config.crash_reports = crash_reports
        if check_for_updates is not None:
            self.config.check_for_updates = check_for_updates
        if self.config_store.save_now():
            delete_answers_of_setup(self.config_dir)

    def handle_base_configuration_update(self, event):
        """
        Handles the update of the base configuration where there are specific things that need to be done.

        Currently hands sendspin_always_on and snapcast_always_on changes to
        the audio service, and starts or stops the Now Playing providers and
        the crash reports. The preview sampler reads its settings live.

        Args:
            event (Event): The event that triggered the update - this will always be a BaseConfigUpdateEvent.
        """
        _LOGGER.debug("Handling base configuration update.")
        if "sendspin_always_on" in event.config:
            self.audio_service.reconcile_sendspin_always_on()
        if "snapcast_always_on" in event.config:
            self.audio_service.reconcile_snapcast_always_on()
        if "now_playing_enabled" in event.config:
            self.reconcile_now_playing_runtime("config_updated")
            # v2 shows the switch there, as local_players.
            self.events.fire_event(ResourceChangedEvent(Resource.NOW_PLAYING, None))
        if "crash_reports" in event.config:
            self.reconcile_crash_reports()
        if "check_for_updates" in event.config:
            self.updates.setting_changed()

    def reconcile_crash_reports(self) -> None:
        """Send crash reports, or stop, as the user chose. No answer is a no,
        and --offline is one whatever the user chose."""
        if self.config.crash_reports is True and not self.offline_mode:
            start_crash_reports()
        else:
            stop_crash_reports()

    def reconcile_now_playing_runtime(self, trigger: str):
        """Start or stop the Now Playing providers from current config.

        Opt-in: with ``now_playing_enabled`` false nothing is started, so no OS
        media session is read and no cover-art lookup leaves the machine.
        Turning it off again stops the providers and clears what was already
        gathered, including the cached artwork - switching a privacy feature
        off should not leave the last thumbnail sitting on disk. A Sendspin
        server's track and cover are not behind the switch, so they stay.

        Same shape as the sendspin reconcile: callers only signal *when* to
        re-check, never *what* to do.
        """
        enabled = self.config.now_playing_enabled
        for players in self._local_players:
            try:
                if enabled:
                    players.start()
                else:
                    players.stop()
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning(
                    "now_playing reconcile (%s) failed for %s: %s",
                    trigger,
                    type(players).__name__,
                    exc,
                )

        if getattr(self, "now_playing", None) is not None:
            try:
                if enabled:
                    self.now_playing.look_for_the_cover()
                else:
                    self.now_playing.purge()
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning(
                    "now_playing reconcile (%s): covers failed: %s",
                    trigger,
                    exc,
                )

        _LOGGER.info(
            "Now Playing %s (%s)",
            "enabled" if enabled else "disabled",
            trigger,
        )

    def dev_enabled(self):
        return self.config.dev_mode

    def _start_audio_device_monitor(self):
        """Start the audio device monitor for the current platform. LedFx runs
        without it, so only the smoke test fails when it can't start. It needs no
        audio device."""
        try:
            self.audio_device_monitor = create_monitor(loop=self.loop, debounce_ms=200)
            if self.audio_device_monitor:
                # Start monitoring with callback to refresh device list
                self.audio_device_monitor.start(self._on_audio_devices_changed)
                _LOGGER.info("Audio device monitor enabled")
            else:
                _LOGGER.debug("Audio device monitoring not available on this platform")
                if self.ci_testing:
                    raise RuntimeError("There is no audio device monitor")
        except Exception as e:
            if self.ci_testing:
                raise
            _LOGGER.warning(
                "Failed to start audio device monitor: %s. "
                "Device list will not update automatically when devices are added/removed.",
                e,
            )

    def _on_audio_devices_changed(self):
        """
        Callback for audio-hotplug library when device changes detected.

        The audio service, which owns the source, refreshes the device list
        and recovers the stream. It fires AudioDeviceListChangedEvent once
        the list is rescanned, which may be after this returns.
        """
        self.audio_service.handle_device_list_change()

        _LOGGER.info("Audio device list updated in response to system change")

    def loop_exception_handler(self, loop, context):
        kwargs = {}
        exception = context.get("exception")
        if exception:
            kwargs["exc_info"] = (
                type(exception),
                exception,
                exception.__traceback__,
            )

        _LOGGER.error(
            "Exception in core event loop: %s",
            context["message"],
            **kwargs,
        )

    def open_ui(self):
        if self.host == "0.0.0.0":
            url = f"http://127.0.0.1:{self.port}"
        else:
            url = self.http.base_url
        try:
            webbrowser.get().open(url)
        except webbrowser.Error:
            _LOGGER.warning(
                "Failed to open default web browser. To access LedFx's web ui, open %s in your browser.",
                url,
            )

    def open_ui_from_tray(self) -> None:
        """Open the page. While LedFx is still starting, it opens once it's ready."""
        if self._page_can_be_opened:
            self.open_ui()
        else:
            call_on_loop(self.loop, self._open_ui_once_possible)

    def _open_ui_once_possible(self) -> None:
        """Loop only."""
        if self._page_can_be_opened:  # since the click
            self.open_ui()
        else:
            self._open_ui_when_possible = True

    def setup_icon_menu(self):
        import pystray

        self.tray_update = TrayUpdate(self, self.icon)
        self.icon.menu = pystray.Menu(
            pystray.MenuItem(f"LedFx - {PROJECT_VERSION}", None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Open", self.open_ui_from_tray, default=True),
            pystray.MenuItem("Check for updates", self.check_for_updates_from_tray),
            self.tray_update.menu_item(),
            pystray.MenuItem("Quit LedFx", self.quit_from_tray),
        )

    def quit_from_tray(self) -> None:
        """Shut down because the user chose "Quit LedFx" in the tray menu.

        A menu action that takes an argument is called with the pystray
        icon, so the menu cannot call stop directly: the icon would become
        the exit code, and the process would exit with status 1. Exit code
        3 is a requested shutdown, as from the API, which entry_point turns
        into status 0 (4 would restart LedFx).
        """
        self.stop(3)

    def setup_visualisation_events(self) -> None:
        """Create the sampler that turns frames into visualisation updates,
        what measures the frames, what hands out the spectrum, the signals and the
        part of the song, and what says when a value that follows the virtuals has
        changed."""
        self.preview_sampler = PreviewSampler(self)
        self.frame_timer = FrameTimer(self.loop)
        self.wled_reports = WledReports(self.loop)
        self.spectrum = Spectrum(self)
        self.derived_changes = DerivedChanges(self)
        self.signals = SignalWatchers(self)
        self.song_parts = SongParts(self)

    def check_for_updates_from_tray(self) -> None:
        """Check for updates because the user chose it in the tray menu.

        The user asked, so the tray shows that LedFx is checking, and the page
        of a newer release opens.
        """
        self.check_and_notify_updates(asked_by_user=True)

    def check_and_notify_updates(self, asked_by_user: bool = False) -> None:
        """
        Checks for updates of LedFx and notifies the user if a new version is available.

        Args:
            asked_by_user (bool): Also show tray notifications that a check
                is under way, and when it fails, and open the page of a newer
                release. It checks also without a yes in check_for_updates. The
                tray menu sets it; the checks at startup and once a day do not,
                and they tell of a new version only once.

        Returns:
            None

        Raises:
            None
        """

        if asked_by_user:
            show_in_tray(
                self,
                "LedFx is running with --offline, so it doesn't check for updates"
                if self.offline_mode
                else "Checking for updates...",
            )
        status, latest = self.updates.look(asked_by_user=asked_by_user)
        nothing_new = NOTHING_NEW.get(status)
        if nothing_new is not None:
            if asked_by_user:
                show_in_tray(self, nothing_new)
            return
        if (
            status == "available"
            and latest is not None
            and self.icon
            and self.icon.HAS_NOTIFICATION
            and (asked_by_user or latest.version != self._version_told)
        ):
            self._version_told = latest.version
            show_in_tray(self, f"A new version of LedFx is available: {latest.version}")
            if not asked_by_user:
                return
            try:
                webbrowser.get().open(latest.url)
            except webbrowser.Error:
                pass

    async def _start_or_stop_on_failure(self, open_ui: bool, pause_all: bool) -> None:
        """Start LedFx, and stop it with exit code 1 if starting fails.

        Python collects no garbage by itself meanwhile: the many new objects of a
        start made it look at everything while the first lights ran."""
        gc.disable()
        try:
            await self.async_start(open_ui=open_ui, pause_all=pause_all)
        except Exception as error:  # noqa: BLE001 - any startup failure stops LedFx
            self.loop_exception_handler(
                self.loop, {"message": "LedFx startup failed", "exception": error}
            )
            self.stop(1)
        finally:
            gc.enable()

    @property
    def stopping(self) -> bool:
        """True once a stop has begun."""
        return self._stopping

    @property
    def quitting(self) -> bool:
        """True once somebody has asked LedFx itself to stop for good. A SIGTERM
        doesn't tell: Docker and Home Assistant also restart LedFx with it. Neither
        does the end for an update, as LedFx is back soon."""
        return self.exit_code in (2, SHUTDOWN_EXIT_CODE)  # 2 is Ctrl-C

    def _on_sigterm(self) -> None:
        _LOGGER.info("Received SIGTERM.")
        self.stop(6)

    def _on_sigint(self, received: int, frame: FrameType | None) -> None:
        """Python runs this on the main thread, between two bytecodes of
        whatever it was running."""
        if self.stopping:
            # Ctrl-C while stopping: give up on the clean stop, as a second
            # Ctrl-C always has. Raised here, it also interrupts stop work
            # that blocks the loop (the config flush, the executor shutdown).
            _LOGGER.warning("Received SIGINT while stopping: exiting now.")
            raise KeyboardInterrupt
        if self._sigint_received:
            # The first Ctrl-C's stop is still waiting for the loop, which
            # something blocks (a device read that hangs). Interrupt that;
            # start() then stops.
            _LOGGER.warning("Received SIGINT again before the stop began.")
            raise KeyboardInterrupt
        self._sigint_received = True
        # The stop runs on the loop, so no KeyboardInterrupt surfaces in
        # whatever callback or task was running, which could swallow it and
        # leave LedFx half-stopped (#2033).
        self.loop.call_soon_threadsafe(self._stop_on_sigint)

    def _stop_on_sigint(self) -> None:
        _LOGGER.info("Received SIGINT.")
        self.stop(2)

    def _install_stop_signal_handlers(self) -> list[InstalledSignalHandler]:
        """Stop cleanly on SIGTERM (systemctl stop, docker stop, kill) and
        on SIGINT (Ctrl-C).

        Returns the handlers installed, for restore_all. Off the main thread
        (the tray runs LedFx in another thread) none can be.
        """
        installed: list[InstalledSignalHandler] = []
        sigterm_handler = self._install_signal_handler(signal.SIGTERM, self._on_sigterm)
        if sigterm_handler is not None:
            installed.append(sigterm_handler)
        sigint_handler = self._install_sigint_handler()
        if sigint_handler is not None:
            installed.append(sigint_handler)
        return installed

    def _install_sigint_handler(self) -> InstalledSignalHandler | None:
        """Handle Ctrl-C in _on_sigint, on every platform.

        Not through the loop (add_signal_handler): a Ctrl-C during a stop
        must interrupt stop work that blocks the loop.

        None when LedFx is not in the main thread.
        """
        previous = signal.getsignal(signal.SIGINT)
        try:
            signal.signal(signal.SIGINT, self._on_sigint)
        except ValueError:  # not the main thread
            return None
        return InstalledSignalHandler(signal.SIGINT, previous)

    def _install_signal_handler(
        self, signum: signal.Signals, on_signal: Callable[[], None]
    ) -> InstalledSignalHandler | None:
        """Run on_signal on the loop when signum arrives.

        None when LedFx is not in the main thread.
        """
        previous = signal.getsignal(signum)
        try:
            self.loop.add_signal_handler(signum, on_signal)
        except NotImplementedError:
            # Windows event loops have no add_signal_handler.
            try:
                signal.signal(signum, RunOnLoop(self.loop, on_signal).handle)
            except ValueError:  # not the main thread
                return None
            return InstalledSignalHandler(signum, previous)
        except (RuntimeError, ValueError):
            # Only the main thread can handle signals; the tray runs LedFx
            # in another thread.
            _LOGGER.debug("No %s handler: LedFx is not in the main thread", signum.name)
            return None
        return InstalledSignalHandler(signum, previous, self.loop)

    def start(self, open_ui=False, pause_all=False):
        start_on_loop(self.loop, self._start_or_stop_on_failure(open_ui, pause_all))
        signal_handlers = self._install_stop_signal_handlers()

        try:
            self.loop.run_forever()
        except KeyboardInterrupt:
            # Ctrl-C with no SIGINT handler (LedFx is not in the main thread),
            # or a second Ctrl-C while stopping.
            if self.stopping:
                raise
            start_on_loop(self.loop, self.async_stop(exit_code=2))
            self.loop.run_forever()
        except BaseException:  # noqa: BLE001
            # Catch all other exceptions and terminate the application. The loop
            # exception handler will take care of logging the actual error and
            # LedFx will cleanly shutdown.
            self.loop.run_until_complete(self.async_stop(exit_code=1))
        finally:
            restore_all(signal_handlers)
            self.loop.stop()
            # A start that was cut short never came to its own.
            gc.enable()

        return self.exit_code

    async def async_start(self, open_ui=False, pause_all=False):
        _LOGGER.info("Starting LedFx, listening on %s:%s", self.host, self.port)
        self.config_store.hold_saves()

        show_in_tray(
            self, "LedFx is running in the background.\nUse the tray icon to open it."
        )

        # Initialize image cache
        cache_config = self.config.image_cache
        init_image_cache(
            self.config_dir,
            max_size_mb=cache_config.max_size_mb,
            max_items=cache_config.max_items,
        )

        self.effects = EffectRegistry(self)
        # Before the devices: their context looks virtuals up in it.
        self.virtuals = VirtualManager(
            self, CoreDeviceFrames(self.preview_sampler, self.events)
        )
        self.found = FoundList(self)
        self.devices = DeviceManager(
            self,
            DeviceContext(
                events=self.events,
                loop=self.loop,
                executor=self.thread_executor,
                settings=CoreSettings(self),
                virtuals=self.virtuals,
                entries=self.config_store,
                lights=self.found,
            ),
        )
        self.hubs = HubManager(self)
        # An effect setting that names a virtual lists this core's virtuals.
        register_enum_source("virtuals", self.virtuals.enum_source())
        self.mdns = Mdns(
            (
                *announced_by_devices(self.devices.classes()),
                SENDSPIN_SERVICE,
                BROKER_SERVICE,
                HOME_ASSISTANT_SERVICE,
                MUSIC_ASSISTANT_SERVICE,
            )
        )
        self.integrations = IntegrationManager(self)
        self.presets = PresetManager(self)
        self.scenes = SceneManager(self)
        self.playlists = PlaylistManager(self)
        self.assets = Assets(self)
        # A setting that names a device, scene or playlist names one of these.
        register_enum_source("devices", self.devices.enum_source())
        register_enum_source("scenes", self.scenes.enum_source())
        register_enum_source("playlists", self.playlists.enum_source())
        self.silence_scene = SilenceSceneController(self)
        self.audio_service.attach_silence_observer(self.silence_scene)
        self.palette = Palette(self)
        register_enum_source("colors", self.palette.colors.enum_source())
        register_enum_source("gradients", self.palette.gradients.enum_source())
        # Before the virtuals, which may run one of them.
        self.pictures = PictureLibrary(self)
        self.saved_effects = SavedEffects(self)
        self.drafts = Drafts(self)
        self.flashes = Flashes(self)
        # Generated on the loop, the settings schemas held up the first GET
        # /api/schema. Pydantic builds a model on first use; a build here and
        # one on the loop at the same moment is a case it allows for.
        schemas_generated = self.loop.run_in_executor(
            self.thread_executor, generate_schemas, schema_models(self)
        )

        # Now Playing drives virtuals through the manager, so it starts once
        # virtuals, effects and gradients exist (Sendspin may push metadata
        # while virtuals load, below). The service itself is cheap and stays
        # up so its REST endpoint can answer - including to turn the feature on.
        # The *providers* are what read the OS media session, and they only run
        # when the user has opted in.
        self.now_playing = NowPlayingService(self)
        self.song_moments = SongMoments(self)
        self.controls = Controls(self)
        if not SENDSPIN_ONLY:
            self._local_players = local_players(self)
        self.reconcile_now_playing_runtime("startup")

        # What the devices themselves say may differ: Twinkly Squares correct their
        # count as they are created.
        pixel_counts_before = stored_pixel_counts(self.config.devices)
        self.devices.create_from_config(self.config.devices)
        await self.devices.async_initialize_devices()
        self.hubs.start()

        # Before the virtuals: a running audio effect starts the audio, which
        # looks for the chosen device among those listed.
        self.sendspin_servers.load()
        self.snapcast_servers.load()

        self.wled_discovery = WLEDDiscovery(self)
        self.virtuals.keep_own_virtuals_whole(pixel_counts_before)
        # Before the first light runs: the threads that draw and this one would wait
        # for each other's turn with Python's interpreter lock. With 200 lights, the
        # building took ten times as long.
        self.http.build_api_v2()
        # Also before, as it stops every thread for a moment.
        freeze_what_stays()
        self.virtuals.create_from_config(self.config.virtuals, pause_all=pause_all)
        self.virtuals.add_missing_own_virtuals()
        self.integrations.create_from_config(self.config.integrations)

        # Start the HTTP server once internal registries are initialized so
        # websockets and REST endpoints are fully ready before the UI opens.
        if await self.http.start(get_ssl_certs(config_dir=self.config_dir)):
            self.config_store.release_saves()
            self.port = self.http.port  # Port 0 is another one by now.

        # Start audio device monitor for OS-level device change notifications
        if not SENDSPIN_ONLY:
            self._start_audio_device_monitor()
            self.audio_service.watch_pipewire()

        # Only open the UI once devices and virtuals have been initialized
        self._page_can_be_opened = True
        if open_ui or self._open_ui_when_possible:
            self.open_ui()

        if self.tray_update is not None:
            self.tray_update.tell_of_last_install()

        start_on_loop(self.loop, self.integrations.activate_integrations())
        self.found.start()

        # The schemas stay too.
        await schemas_generated
        freeze_what_came_since()

        if self.ci_testing:
            check_modules()
            check_license()
            check_support_package()
            await asyncio.to_thread(check_licenses)
            await asyncio.to_thread(check_live_beat)
            if sys.platform == "win32":
                await check_windows_media()
            _LOGGER.info("No module is missing")
            # Frozen/Docker jobs must load and exercise the shipped extension.
            # Capture mode never opens a socket or contacts a physical receiver.
            from led_protocols import E131Sender
            from led_protocols.e131 import ChannelLayout, E131Destinations

            sender = E131Sender._test_sender(
                ChannelLayout(3),
                E131Destinations.multicast(),
                source_name="ci-smoke",
                mode="capture",
            )
            try:
                sender.send(bytes([12, 13, 14]))
                packets = sender._engine.captures()
                if len(packets) != 2 or packets[0][0][126:129] != bytes([12, 13, 14]):
                    raise RuntimeError("Native E1.31 smoke check failed")
            finally:
                sender.close(False)
            _LOGGER.info("Native E1.31 capture smoke passed")
            await check_web_page(self.http.base_url)
            _LOGGER.info("Web pages smoke passed")
            await asyncio.sleep(5)
            self.stop(5)
        if not self.offline_mode:
            # Beside the start: the lights don't wait for GitHub's answer.
            start_on_loop(
                self.loop,
                self.updates.look_every_day(self.check_and_notify_updates),
            )

        await self._start_output(pause_all)

    async def _start_output(self, pause_all: bool) -> None:
        """Bring back the output: recovery, or the startup scene and playlist."""
        silence_scene = self.silence_scene
        if silence_scene is None:  # created by async_start just before
            return
        recovery_outcome = await silence_scene.recover_startup()
        if self._stopping:
            # A stop began while recovery read its journal. Its shutdown
            # listeners have already blanked the LEDs; starting a scene now
            # would light them again.
            _LOGGER.debug("LedFx is stopping: not starting the startup output.")
            return
        if recovery_outcome == StartupRecoveryOutcome.NO_RECOVERY:
            self._activate_startup_scene()
            await self._handle_startup_playlist()
        if silence_scene.state in ("normal", "recovery_failed"):
            silence_scene.start_monitoring()

        if pause_all:
            # pause at the virtuals level
            self.virtuals.set_paused(True)

    def _activate_startup_scene(self) -> None:
        """Activate the configured startup scene, if any (skipped in safe mode)."""
        if self.config.startup_scene_id == "":
            return
        try:
            activated = self.scenes.activate(self.config.startup_scene_id)
        except SafeMode:
            _LOGGER.debug("startup_scene_id not activated: safe mode")
            return
        if activated:
            _LOGGER.info(
                "Startup scene %s activated.",
                self.scenes.log_name(self.config.startup_scene_id),
            )
        else:
            _LOGGER.warning(
                "startup_scene_id: %s not found.", self.config.startup_scene_id
            )

    async def _handle_startup_playlist(self):
        """Activate the configured startup playlist, if any."""
        if self.config.startup_playlist_id != "":
            pid = self.config.startup_playlist_id
            try:
                started = await self.playlists.start(pid)
            except SafeMode:
                _LOGGER.debug("startup_playlist_id not started: safe mode")
                return
            if started:
                _LOGGER.info(
                    "Startup playlist %s started.",
                    self.playlists.log_name(pid),
                )
            else:
                _LOGGER.warning(
                    "Startup playlist %s could not be started.",
                    self.playlists.log_name(pid),
                )

    def stop(self, exit_code: int) -> None:
        start_on_loop(self.loop, self.async_stop(exit_code))

    async def _stop_playlist(self) -> None:
        """Stop the running playlist. The stop goes on, whatever happens here."""
        # async_start creates the manager; a stop can come before that.
        playlists: PlaylistManager | None = getattr(self, "playlists", None)
        if playlists is None:
            return
        try:
            # Not the user's stop: that would give up what the silence scene
            # is to bring back at the next start.
            with self.events.automated():
                await playlists.stop()
        except Exception:
            _LOGGER.exception("Failed to stop the playlist on shutdown")

    async def _close_integrations(self) -> None:
        # async_start creates the manager; a stop can come before that.
        integrations: IntegrationManager | None = getattr(self, "integrations", None)
        if integrations is not None:
            await integrations.close_all_connections()

    async def _close_audio(self) -> None:
        """Close the audio stream. The stop goes on, whatever happens here."""
        try:
            await self.audio_service.close()
        except asyncio.CancelledError:
            # The stream still closes on its own thread.
            _LOGGER.debug("Stopped waiting for the audio stream to close")
        except Exception:
            _LOGGER.exception("Failed to close the audio stream on shutdown")

    async def _shut_down_executor(self) -> None:
        """Wait until the work of the executor and of asset_work has finished
        and their threads have ended, with the loop still running: that work
        may itself be waiting on the loop.

        The shutdown runs on a thread of its own. It cannot run in the
        executor itself (asyncio.to_thread would put it there, as the
        executor is the loop's default): a worker cannot join itself.

        Cancelled, it still waits for the shutdown before it stops as
        cancelled, and it never joins a thread on the loop.
        """
        shutdown_thread = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="Ending workers"
        )
        try:
            shutdown = asyncio.get_running_loop().run_in_executor(
                shutdown_thread, self._end_worker_threads
            )
            try:
                await asyncio.shield(shutdown)
            except asyncio.CancelledError:
                await shutdown
                raise
        finally:
            # Its one thread has finished the shutdown, or (cancelled a
            # second time) finishes it alone: never wait for it here.
            shutdown_thread.shutdown(wait=False)

    def _end_worker_threads(self) -> None:
        self.thread_executor.shutdown()
        self.asset_work.shut_down()

    async def async_stop(self, exit_code):
        if self._stopping:
            _LOGGER.debug("LedFx is already stopping (exit code %s).", exit_code)
            return
        self._stopping = True
        self.exit_code = exit_code
        # From the start: the HTTP server's stop waits for open requests, and
        # one may wait for the address of a picture's server.
        with lookups_given_up():
            await self._stop_everything(exit_code)
        return exit_code

    async def _stop_everything(self, exit_code: int) -> None:
        _LOGGER.info("Stopping LedFx.")
        closing_integrations: asyncio.Task[None] | None = None
        try:
            try:
                _LOGGER.info("%s", self.EXIT_CODES.get(exit_code, "Unknown exit code."))
                self.preview_sampler.close()
                # Before the lights go dark: its next scene would be refused.
                await self._stop_playlist()
                # Fire a shutdown event
                self.events.fire_event(LedFxShutdownEvent())
                # It begins after the event's listeners: from then on, none
                # connects again.
                closing_integrations = asyncio.create_task(self._close_integrations())

                # Stop audio device monitor. On Linux it joins its thread
                # (up to 2 s), so run it off the loop: the HTTP server is
                # still accepting connections and must keep answering.
                if self.audio_device_monitor:
                    try:
                        await asyncio.to_thread(self.audio_device_monitor.stop)
                    except Exception as e:  # noqa: BLE001
                        _LOGGER.warning("Error stopping audio device monitor: %s", e)

                for players in self._local_players:
                    try:
                        players.stop()
                    except Exception as e:  # noqa: BLE001
                        name = type(players).__name__
                        _LOGGER.warning("Error stopping %s: %s", name, e)

                _LOGGER.info("Stopping HTTP Server...")
                await self.http.stop()

            finally:
                # Device-owned work must drain even if an earlier shutdown
                # operation failed, while its executor is still available.
                # async_start creates the registry; earlier startup failures can
                # reach shutdown before there are any devices to drain.
                devices = getattr(self, "devices", None)
                if devices is not None:
                    await devices.async_shutdown_devices()
                # The lights are dark and the devices closed: nothing draws
                # from now on. Its threads are daemons, so a frame that
                # hangs can't keep LedFx running.
                if not await asyncio.to_thread(self.drawing.stop, DRAWING_STOP_SECONDS):
                    _LOGGER.warning(
                        "A frame did not end within %s s of stopping",
                        DRAWING_STOP_SECONDS,
                    )
                if closing_integrations is not None:
                    await asyncio.wait(
                        {closing_integrations}, timeout=INTEGRATIONS_CLOSE_SECONDS
                    )

            # Cancel all the remaining task and wait
            tasks = [
                task
                for task in asyncio.all_tasks()
                if task is not asyncio.current_task()
            ]
            if tasks:
                _LOGGER.debug("Killing %s tasks prior to shutdown...", len(tasks))
                # Cancel all tasks concurrently
                group = asyncio.gather(*tasks, return_exceptions=True)
                group.cancel()
                # Wait for all tasks to be cancelled
                try:
                    await group
                except asyncio.CancelledError:
                    pass
                _LOGGER.debug("All tasks killed.")

        except Exception as e:  # noqa: BLE001
            _LOGGER.error("An error occurred while stopping: %s", e)
            self.exit_code = 1
        except BaseException:  # noqa: BLE001, S110
            # A cancel or interrupt must not cut shutdown short: finish the
            # cleanup below and return the exit code, as the start() paths
            # that await this expect.
            pass

        finally:
            # Write any debounced change, even if shutdown above failed.
            try:
                self.config_store.flush_sync()
            except Exception:  # must not skip loop.stop() below
                _LOGGER.exception("Failed to flush config on shutdown")
            await self._close_audio()
            try:
                await self._shut_down_executor()
            except asyncio.CancelledError:
                # The executor still shuts down on its own thread; finish
                # stopping regardless, as for any other interruption above.
                _LOGGER.debug("Stopped waiting for the executor to shut down")
            self.log_queue.remove()
            self.loop.stop()
