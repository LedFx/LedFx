"""The audio service: one owner for the audio source (#2200).

The core owns one AudioService, and the service owns the one audio source.
It creates the source when something first subscribes (an audio effect,
the silence scene) or when Sendspin's or Snapcast's always-on wants it, and
keeps it for the life of LedFx. Nothing else creates a source.

Effects subscribe through the service and read the audio state through
its accessors (EffectHost.audio_service in ledfx/plugin_host.py) instead
of the source's private attributes. The audio callback and the Sendspin
stream report to the silence observer the core attached here.

Choosing the audio input device goes through select_device, which the v1
API and MQTT both call.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

import aubio

from ledfx import audio_devices
from ledfx.audio_inputs import (
    WEB_AUDIO,
    AudioInput,
    InputState,
    InputStatus,
    KnownInput,
    input_id,
    split_name,
)
from ledfx.effects.audio import (
    SENDSPIN_ONLY,
    AudioAnalysisSource,
    AudioInputSource,
    NetworkSourceKind,
    OnDone,
    SilenceObserver,
    is_snapcast_device,
    name_for_people,
    network_device_name,
)
from ledfx.errors import Invalid, Unavailable, UnknownId, ensure_writable
from ledfx.events import (
    AudioDeviceListChangedEvent,
    Resource,
    ResourceChangedEvent,
)
from ledfx.loop_thread import assert_loop_thread, call_on_loop, off_the_loop
from ledfx.messages import Message, Told
from ledfx.pipewire_watch import PipeWireWatch, pipewire_socket
from ledfx.sound_watch import SoundWatch

if TYPE_CHECKING:
    from ledfx.configuration.models import AudioConfig, LedFxConfig, MelbanksConfig
    from ledfx.core import LedFxCore

_LOGGER = logging.getLogger(__name__)

# How long somebody who asks for the inputs waits for them. A Sendspin stream
# takes up to 10 s to close before that.
LOOK_LIMIT_SECONDS = 30.0


AudioCallback = Callable[[], object]  # what it returns is ignored
"""Called on every audio frame, on the audio thread."""


@dataclass(frozen=True, eq=False)
class HandedConfig:
    """An audio config handed to the source, and the shared config it was
    read from."""

    audio: Mapping[str, object]
    shared: LedFxConfig


class AudioService:
    """The audio source's public face. Its accessors are safe from any
    thread: they read values the audio thread replaces whole."""

    def __init__(self, core: LedFxCore) -> None:
        self._core = core
        self._silence_observer: SilenceObserver | None = None
        self._sound = SoundWatch(self._sound_began_or_ended)
        self._pipewire: PipeWireWatch | None = None
        self._look: asyncio.Future[Exception | None] | None = None  # the latest
        self._source: AudioAnalysisSource | None = None
        # Effects subscribe from the loop and from render threads, so two
        # first subscribers must not both create a source. Creating one opens
        # no stream, so nothing waits here for an open.
        self._source_lock = threading.Lock()
        # Guards the shared audio config between the loop, which stores the
        # configs it accepts, and the source's stream changes, which write
        # back what they resolve from one: only while the config the source
        # took last is also the last one handed to it.
        self._audio_config_lock = threading.Lock()
        self._audio_config_handed: HandedConfig | None = None
        self._audio_config_taken: HandedConfig | None = None

    def attach_silence_observer(self, observer: SilenceObserver) -> None:
        """Tell observer every sample's volume from now on. Loop only: the
        core attaches its silence scene controller when it creates it."""
        self._silence_observer = observer

    def report_volume(self, volume: float | None) -> None:
        """Note whether a sample has sound, and pass its filtered volume to
        the silence observer, if one is attached. Called by the audio callback;
        safe from any thread."""
        if volume is not None and volume > self._core.config.audio.min_volume:
            self._sound.heard(self._core.loop)
        observer = self._silence_observer
        if observer is not None:
            observer.report_volume(volume)

    def report_source_silence(self, reason: str) -> None:
        """Tell the silence observer, if one is attached, that the source is
        silent (a Sendspin stream paused or disconnected). Safe from any
        thread."""
        observer = self._silence_observer
        if observer is not None:
            observer.report_source_silence(reason)

    def report_source_unknown(self, reason: str) -> None:
        """Tell the silence observer, if one is attached, to go by the
        samples' volume again. Safe from any thread."""
        observer = self._silence_observer
        if observer is not None:
            observer.report_source_unknown(reason)

    def subscribe(self, callback: AudioCallback) -> AudioAnalysisSource:
        """Call callback on every audio frame from now on, starting the
        source (and its stream) if need be. Returns the source, to read the
        analysis from. Safe from any thread."""
        source = self.start_source()
        source.subscribe(callback)
        return source

    def unsubscribe(self, callback: AudioCallback) -> None:
        """Stop calling callback. The stream closes a while after its last
        subscriber leaves (AudioInputSource.unsubscribe). Safe from any
        thread."""
        source = self._source
        if source is not None:
            source.unsubscribe(callback)

    def _finished_source(self) -> AudioAnalysisSource | None:
        """The source, or None if there is none: a source being started on
        another thread (from the config as it was) is waited for, so a
        config change reaches it instead of being lost."""
        with self._source_lock:
            return self._source

    def start_source(self) -> AudioAnalysisSource:
        """The source, created from the audio config if there is none yet.
        Safe from any thread: two first callers get the same source. A new
        source's stream is closed: its first subscribe, or open_stream,
        opens it."""
        with self._source_lock:
            if self._source is None:
                self._source = AudioAnalysisSource(
                    self._core,
                    self._hand_over_audio_config(),
                    silence_observer=self,
                )
            return self._source

    def apply_audio_config(self, audio: AudioConfig) -> None:
        """The API stored a new audio config: the source, if there is one,
        takes it, and Sendspin's and Snapcast's always-on are checked again, as
        the device may now be one of their servers. Loop only.

        It stores the config the API accepted again, under the audio config
        lock: a write-back from an older stream change may have landed over
        it, and none lands after."""
        handed = self._store_audio_config(audio)
        source = self._finished_source()
        if source is not None:
            source.update_config_in_turn(handed)
        self.reconcile_sendspin_always_on()
        self.reconcile_snapcast_always_on()

    def apply_melbanks_config(self, melbanks: MelbanksConfig) -> None:
        """The API stored new melbank settings: the source's melbanks are
        rebuilt with them. A source started later reads them itself. Loop
        only."""
        source = self._finished_source()
        if source is not None:
            source.change_melbanks(melbanks)

    def reconcile_sendspin_always_on(self) -> None:
        """Keep the stream open while Sendspin's always-on asks for it, and
        let it go when it no longer does. Loop only: startup, a change to
        the Sendspin servers and a config change call it.

        With always-on set and a Sendspin device chosen, the source starts
        (or takes the config again) and opens its stream. With always-on
        off, an open stream nothing listens to stops, off the loop.
        """
        config = self._core.config
        if not config.sendspin_always_on:
            source = self._source
            if source is not None:
                source.release_unused_stream()
            return
        if AudioInputSource.sendspin_chosen(config.audio):
            self._start_for_always_on("Sendspin")

    def reconcile_snapcast_always_on(self) -> None:
        """The same for Snapcast's always-on, while a Snapcast server is the
        chosen device. Loop only."""
        config = self._core.config
        if SENDSPIN_ONLY or not is_snapcast_device(config.audio.audio_device_name):
            return
        if config.snapcast_always_on:
            self._start_for_always_on("Snapcast")
        elif self._source is not None:
            self._source.release_unused_stream()

    def _start_for_always_on(self, kind: NetworkSourceKind) -> None:
        """Start the source, or hand it the config again, and open its stream."""
        audio = self._core.config.audio
        _LOGGER.info(
            "%s always-on: starting audio (device %s, name=%r)",
            kind,
            audio.audio_device,
            audio.audio_device_name,
        )
        source = self._source
        try:
            if source is None:
                self.start_source().open_stream()
            else:
                source.update_config_in_turn(self._hand_over_audio_config())
        except Exception as exc:  # noqa: BLE001 - startup goes on without it
            _LOGGER.warning("%s always-on could not start audio: %s", kind, exc)

    async def look_for_inputs(self) -> None:
        """Do what handle_device_list_change does because someone asks for it, and
        wait until it is done. Raises Unavailable when it fails, or takes longer
        than LOOK_LIMIT_SECONDS: a driver can hang. Then the next caller waits
        for the same look, as another would only queue behind it. Loop only."""
        look = self._look
        if look is None or look.done():
            look = self._look = self._start_look()
        await asyncio.wait([look], timeout=LOOK_LIMIT_SECONDS)
        what = "The list of sound inputs"
        if not look.done():
            raise Unavailable(
                what,
                "this computer's sound system doesn't answer",
                told=Message(
                    "sound_system_not_answering",
                    "This computer's sound system isn't responding, so LedFx can't "
                    "list the sound inputs.",
                ),
            )
        error = look.result()
        if error is not None:
            raise Unavailable(
                what,
                str(error) or type(error).__name__,
                told=Message(
                    "audio_inputs_not_listed", "LedFx could not list the sound inputs."
                ),
            ) from error

    def _start_look(self) -> asyncio.Future[Exception | None]:
        """Handle a device list change. The future gets the error, if it fails."""
        look: asyncio.Future[Exception | None] = self._core.loop.create_future()

        def tell(error: Exception | None) -> None:
            call_on_loop(self._core.loop, look.set_result, error)

        self.handle_device_list_change(on_done=tell)
        return look

    def handle_device_list_change(self, on_done: OnDone | None = None) -> None:
        """The system's audio devices changed: refresh the list and, with a
        source, find its device again and open its stream if something
        wants it, in turn with its other stream changes. Then it fires
        AudioDeviceListChangedEvent, so a listener that reads the device
        list gets the new one. Loop only: the core's audio-hotplug monitor
        calls it. The refresh can take seconds, so it runs off the loop, and
        this returns before it is done. on_done is called then, on any thread,
        with the error if it failed, but not once LedFx is stopping."""
        source = self._finished_source()
        if source is None:
            off_the_loop(
                self._core.loop,
                self._refresh_without_a_source,
                on_done,
                name="Audio devices",
            )
            return
        source.handle_device_list_change_in_turn(on_done)

    def watch_pipewire(self) -> None:
        """Refresh the device list and open the stream again when PipeWire has
        restarted, as when a device is plugged in. Loop only: the core calls it
        as it starts."""
        if sys.platform != "linux":
            return
        self._pipewire = PipeWireWatch(
            pipewire_socket(), on_restart=self.handle_device_list_change
        )
        self._pipewire.start()

    def pipewire_is_away(self) -> bool:
        """Whether PipeWire has stopped, and LedFx waits for it to come back. Safe
        from any thread."""
        return self._pipewire is not None and self._pipewire.is_away

    def _refresh_without_a_source(self, on_done: OnDone | None) -> None:
        """Refresh the device list. Off the loop."""
        try:
            AudioInputSource.refresh_device_list(self._core)
        except Exception as error:
            if on_done is not None:
                on_done(error)
            raise
        if self._core.stopping:
            return
        self._core.events.fire_event(AudioDeviceListChangedEvent())
        # A source started meanwhile may know its device by its old index.
        source = self._finished_source()
        if source is not None:
            source.handle_device_list_change_in_turn(on_done)
        elif on_done is not None:
            on_done(None)

    def select_device(self, index: float) -> None:
        """Choose the audio input device: store its index and name, switch
        the running source to it and save. Loop only.

        Raises SafeMode in safe mode, then Invalid when no input device has
        this index now. Storing the device's current name replaces a stale
        one, so the choice is found by name if the indexes move before the
        next start. A source started later reads the stored choice. With
        no source yet, choosing a Sendspin server opens its stream at once
        when Sendspin's always-on is set, as it would at start-up.
        """
        assert_loop_thread(self._core.loop)
        ensure_writable(self._core)
        self.ensure_input_device(index)
        self.let_portaudio_try_again()
        device_index = int(index)  # JSON may name device 2 as 2.0
        # Under the source lock, a source being started finishes first (it
        # stores the config it started from), and one started after this
        # starts from the choice.
        with self._source_lock:
            source = self._source
            config = self._core.config
            selected = config.audio.model_copy(
                update={
                    "audio_device": device_index,
                    "audio_device_name": self.device_name(device_index),
                    "audio_device_id": self.device_id(device_index),
                }
            )
            handed = self._store_audio_config(selected)
        if source is not None:
            source.update_config_in_turn(handed)
        else:
            # Nothing has listened since start-up, so nothing would open the
            # stream until an audio effect starts.
            self.reconcile_sendspin_always_on()
            self.reconcile_snapcast_always_on()
        self._core.config_store.request_save()
        for resource in (Resource.CONFIG, Resource.AUDIO_DEVICE):
            self._core.events.fire_event(ResourceChangedEvent(resource, None))

    @staticmethod
    def let_portaudio_try_again() -> None:
        """Someone chose an input, or restarts LedFx: if PortAudio failed to
        start, the next open tries it at once. An effect that starts otherwise
        tries it only after a while, as each failed try stays in memory. Safe
        from any thread."""
        AudioInputSource.let_portaudio_try_again()

    @staticmethod
    def ensure_input_device(index: float, *, loc: tuple[str | int, ...] = ()) -> None:
        """Raise Invalid, at loc, when no input device has this index now."""
        if isinstance(index, bool) or index not in audio_devices.valid_device_indexes():
            raise Invalid(
                Message(
                    "audio_input_index_unknown",
                    "Invalid device index [{index}]",
                    index=index,
                ),
                loc=loc,
            )

    def _store_audio_config(self, audio: AudioConfig) -> Mapping[str, object]:
        """Make audio the shared audio config, and return it to hand to the
        source. Loop only. A write-back from a stream change that took an
        earlier config is dropped from now on."""
        with self._audio_config_lock:
            shared = self._core.config
            shared.audio = audio
            self._audio_config_handed = HandedConfig(audio.model_dump(), shared)
            return self._audio_config_handed.audio

    def _hand_over_audio_config(self) -> Mapping[str, object]:
        """The shared audio config as it is, to hand to the source."""
        with self._audio_config_lock:
            shared = self._core.config
            self._audio_config_handed = HandedConfig(shared.audio.model_dump(), shared)
            return self._audio_config_handed.audio

    def take_audio_config(self, config: Mapping[str, object]) -> None:
        """The source begins a config change with config. If it is the very
        object handed over last, the source's write-backs land from now on.
        If not, a newer one is queued behind: they are dropped till that
        one begins."""
        with self._audio_config_lock:
            handed = self._audio_config_handed
            if handed is not None and config is handed.audio:
                self._audio_config_taken = handed

    def write_back_audio_config(self, audio: AudioConfig) -> bool:
        """Store what the source resolved from the config it took: a device
        index, a normalised config. Safe from any thread. Returns False, and
        stores nothing, if a newer config has been handed over since, or an
        import or a reset has replaced the whole config."""
        with self._audio_config_lock:
            taken = self._audio_config_taken
            shared = self._core.config
            if taken is not self._audio_config_handed:
                return False
            if taken is not None and taken.shared is not shared:
                return False
            shared.audio = audio
            return True

    def restart_server_stream(self, kind: NetworkSourceKind, server_id: str) -> None:
        """Reopen the stream if it uses this server, so it connects with the
        server's settings as they are now (a new address or client name). Loop
        only: the server's owner calls it after saving the change.

        The stream opens again only if something still wants it: an effect
        listening, or this kind's always-on. A stream that failed to open on
        the chosen server opens with the new settings, also if something wants
        it.
        """
        # The source checks whether the stream is on this server, in turn with
        # an open under way: until that ends, nobody knows which one it is on.
        source = self.source
        if source is not None:
            source.reopen_stream_on(network_device_name(kind, server_id))

    def open_server_stream(self, kind: NetworkSourceKind, server_id: str) -> None:
        """Open the stream on this server, which has just been added, if it is
        the chosen input and something wants sound: an effect listening, or
        this kind's always-on. Loop only: the server's owner calls it after
        saving the server.

        An open already under way, or asked for before, opens the stream
        once: this finds it open. A choice of another input wins."""
        source = self.source
        if source is not None:
            source.open_stream_on(network_device_name(kind, server_id))

    def close_server_stream(self, kind: NetworkSourceKind, server_id: str) -> None:
        """Close the stream if it uses this server, which has been removed.
        Loop only."""
        source = self.source
        if source is not None:
            source.close_stream(network_device_name(kind, server_id))

    def take_up_web_audio(self, client: str) -> None:
        """Listen to this browser, which has just become an input, if it is the
        chosen one and something wants sound. An input that was opened while it was
        away is closed. Loop only."""
        source = self.source
        if source is not None:
            source.take_up(f"{WEB_AUDIO}: {client}")

    @staticmethod
    def device_name(index: int) -> str:
        """The name stored with a device index: the name of the input device
        with that index now, or "" when there is none."""
        return audio_devices.input_devices().get(index, "")

    @staticmethod
    def device_id(index: int) -> str | None:
        """The id stored with a device index: the id of the input device with
        that index now, or None when there is none."""
        return audio_devices.input_id(index)

    @staticmethod
    def input_by_id(id: str, *, loc: tuple[str | int, ...] = ()) -> AudioInput:
        """The input with this id. Raises UnknownId, at loc, when it isn't
        there now."""
        for audio_input in audio_devices.inputs():
            if audio_input.id == id:
                return audio_input
        raise UnknownId("audio input", id, loc=loc)

    def chosen_input_id(self) -> str | None:
        """The id of the chosen input, whether or not it is there now, or
        None when none is chosen."""
        chosen = self._chosen_input()
        return None if chosen is None else chosen.id

    def _chosen_input(self) -> KnownInput | None:
        """The chosen input. A config from before the ids has only a name, or
        only an index."""
        audio = self._core.config.audio
        if not audio.audio_device_name:
            # With only Sendspin, only a name selects a server.
            if SENDSPIN_ONLY:
                return None
            for audio_input in audio_devices.inputs():
                if audio_input.index == audio.audio_device:
                    return audio_input
            return None
        full_name = audio.audio_device_name
        source = self._source
        found = (
            audio_devices.find_stored_input(
                full_name, audio.audio_device_id, audio.audio_device
            )
            if source is None
            else source.find_chosen_by(audio)
        )
        if found is not None:
            return found
        id = audio.audio_device_id or input_id(full_name)
        if any(i.id == id for i in audio_devices.inputs()):
            # An equal one that is there has got it. No listed input has number 0, so
            # a client that sends this id back never chooses another one.
            id = input_id(full_name, 0)
        host_api, name = split_name(full_name)
        return KnownInput(id=id, host_api=host_api, name=name)

    def input_status(self) -> InputStatus:
        """The audio inputs, which is chosen, which is open, and whether LedFx
        hears something. Only looks: opens nothing. Loop only."""
        inputs = audio_devices.inputs()
        chosen = self._chosen_input()
        active = AudioInputSource.active_input()
        is_missing = chosen is not None and chosen.id not in {i.id for i in inputs}
        return InputStatus(
            inputs=inputs,
            missing=chosen if is_missing else None,
            chosen_id=None if chosen is None else chosen.id,
            active_id=None if active is None else active.id,
            state=self._input_state(),
            reason=self._input_reason(chosen, active, is_missing),
            beat_reason=self._beat_reason(),
        )

    def _input_state(self) -> InputState:
        if self.stream_active and self.hears_sound:
            return "running"
        if self.input_problem() is not None:
            return "failed"
        return "silent" if self.stream_active else "idle"

    @property
    def hears_sound(self) -> bool:
        """Whether the sound was louder than min_volume within the last second."""
        return self._sound.hears_sound()

    def _sound_began_or_ended(self) -> None:
        self._say_running_or_silent()
        self._core.song_parts.tell()

    def _say_running_or_silent(self) -> None:
        """Tell the clients that the open input changed between the two. The
        source tells that it closes."""
        if self.stream_active and not self._core.stopping:
            self._core.events.fire_event(
                ResourceChangedEvent(Resource.AUDIO_DEVICE, None)
            )

    def _input_reason(
        self, chosen: KnownInput | None, active: AudioInput | None, is_missing: bool
    ) -> Told | None:
        """What is wrong with the chosen input, for people, or None."""
        problem = self.input_problem()
        if problem is not None or not self.stream_active:
            return problem
        if chosen is None or (active is not None and active.id == chosen.id):
            return None
        if is_missing:
            if active is None:
                return Message(
                    "audio_input_missing",
                    "{name} isn't available.",
                    name=name_for_people(chosen.full_name),
                )
            return Message(
                "audio_input_missing_uses_another",
                "{name} isn't available, so LedFx is listening to {other}.",
                name=name_for_people(chosen.full_name),
                other=name_for_people(active.full_name),
            )
        if active is None:
            return Message(
                "audio_input_not_used",
                "{name} is available, but LedFx isn't listening to it.",
                name=name_for_people(chosen.full_name),
            )
        refused = None if self._source is None else self._source.refused_input
        if refused is not None and refused.id == chosen.id:
            if refused.in_use:
                return Message(
                    "audio_input_in_use_uses_another",
                    "Another program is using {name} exclusively, so LedFx is "
                    "listening to {other}.",
                    name=name_for_people(chosen.full_name),
                    other=name_for_people(active.full_name),
                )
            return Message(
                "audio_input_refused_uses_another",
                "LedFx couldn't open {name}, so it's listening to {other}.",
                name=name_for_people(chosen.full_name),
                other=name_for_people(active.full_name),
            )
        # It came back, and LedFx hasn't tried it yet.
        return Message(
            "audio_input_not_used_uses_another",
            "{name} is available, but LedFx is listening to {other}.",
            name=name_for_people(chosen.full_name),
            other=name_for_people(active.full_name),
        )

    def _beat_reason(self) -> Told | None:
        """Why the beat isn't found in the chosen way, for people, or None."""
        return None if self._source is None else self._source.beat_problem()

    async def close(self) -> None:
        """Close the stream for good: LedFx is stopping. Loop only: the stop
        awaits it before it shuts the executor down. Waits at most
        SHUTDOWN_CLOSE_SECONDS (AudioInputSource.close_for_shutdown)."""
        if self._pipewire is not None:
            await self._pipewire.stop()
        source = self._source
        if source is not None:
            await source.close_for_shutdown()
        # A restart runs the next core in this process.
        self.let_portaudio_try_again()

    @property
    def source(self) -> AudioAnalysisSource | None:
        """The audio source, or None until something starts one."""
        return self._source

    def measured_volume(self) -> float | None:
        """The filtered volume LedFx hears now, or None while it hears
        nothing (AudioInputSource.measured_volume)."""
        source = self._source
        if source is None:
            return None
        return source.measured_volume()

    def input_problem(self) -> Told | None:
        """Why LedFx can't read the open input, or why none could be opened when
        one was last needed, in a sentence for people, or None. Safe from any
        thread."""
        source = self._source
        if source is None:
            return None
        return source.input_problem()

    @property
    def min_volume(self) -> float:
        """The volume below which audio counts as silence."""
        source = self.source
        if source is None:
            return self._core.config.audio.min_volume
        return source.min_volume

    def frequency_domain(self) -> aubio.cvec | None:
        """The latest frame's spectrum, or None without a source."""
        source = self.source
        if source is None:
            return None
        return source.frequency_domain()

    def tempo_bpm(self) -> float:
        """The tempo the beat tracker hears, in beats per minute; 0.0
        without a source."""
        source = self.source
        if source is None:
            return 0.0
        return source.tempo_bpm()

    def tempo_confidence(self) -> float:
        """How sure the beat tracker is of its tempo; 0.0 without a source."""
        source = self.source
        if source is None:
            return 0.0
        return source.tempo_confidence()

    @property
    def stream_active(self) -> bool:
        """Whether an audio stream is open."""
        return AudioInputSource.stream_active()

    @property
    def active_device_name(self) -> str | None:
        """The name of the device the open stream uses, or None."""
        return AudioInputSource.active_device_name()
