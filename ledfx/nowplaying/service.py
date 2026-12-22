"""Now Playing Service implementation.

Centralized service managing current media playback state.
Receives normalized metadata from providers and exposes a single
source of truth for the rest of LedFx.
"""

import contextlib
import hashlib
import io
import logging
import time
from dataclasses import dataclass, replace
from pathlib import Path

from PIL import Image
from pydantic import ValidationError

from ledfx.assets import (
    NOW_PLAYING_COVER,
    NOW_PLAYING_FOLDER,
    STAGED_PREFIX,
    STAGED_SUFFIX,
    StagedAsset,
    get_assets_directory,
    invalidate_thumbnails,
    resolve_safe_asset_path,
    stage_asset,
    withdraw_asset,
)
from ledfx.configuration.fields import VirtualIdStr
from ledfx.configuration.models import GlobalEffectUpdate, NowPlayingConfig
from ledfx.configuration.presets import resolve_preset
from ledfx.errors import Conflict, Invalid, LedFxError, NotFound, SafeMode
from ledfx.events import (
    NowPlayingArtworkChangedEvent,
    NowPlayingClearedEvent,
    NowPlayingGradientChangedEvent,
    NowPlayingMetadataChangedEvent,
    NowPlayingTrackChangedEvent,
    Resource,
    ResourceChangedEvent,
    SongDetectedEvent,
)
from ledfx.loop_thread import assert_loop_thread
from ledfx.now_playing_references import (
    ALBUM_ART_EFFECT_TYPE,
    TRACK_TEXT_EFFECT_TYPE,
)
from ledfx.nowplaying.album_art.musicbrainz import MusicBrainzArtProvider
from ledfx.nowplaying.album_art.resolver import AlbumArtResolver
from ledfx.nowplaying.models import (
    ArtworkReference,
    NowPlayingState,
    TrackMetadata,
)
from ledfx.nowplaying.normalise import (
    normalise_album,
    normalise_artist,
    normalise_title,
)
from ledfx.utilities.gradient_extraction import extract_gradient_metadata
from ledfx.utilities.security_utils import (
    MAX_IMAGE_SIZE_BYTES,
    build_browser_request,
    error_for_log,
    is_allowed_image_extension,
    safe_urlopen_within,
    url_for_log,
    validate_pil_image,
    validate_url_safety,
)

_LOGGER = logging.getLogger(__name__)


# Sources that bring the cover along. A new track of theirs starts no lookup;
# SMTC asks for one with request_album_art_lookup when a player has no cover.
_SOURCES_WITH_OWN_ARTWORK = {"sendspin", "smtc"}
# The sources now_playing_enabled switches: the players on this computer.
# A Sendspin server that the user added is not one of them.
_SWITCHED_SOURCES = {"smtc", "mpris"}

# Higher number = higher priority.  A source will pre-empt the current
# active source if its priority is strictly greater.
# smtc is a passive system-wide poller; sendspin is an explicit integration.
_SOURCE_PRIORITY: dict[str, int] = {
    "sendspin": 10,
    "mpris": 2,
    "smtc": 1,
}

# Content-type to file extension mapping
_EXTENSION_MAP = {
    "image/gif": ".gif",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/bmp": ".bmp",
    "image/tiff": ".tiff",
}

# A cover is worth this long: the next one waits for it.
ARTWORK_DOWNLOAD_SECONDS = 10.0


def _remove_leftover_covers(config_dir: str | None) -> None:
    """A LedFx killed while it prepared a cover left its private file behind."""
    if config_dir:
        covers = Path(get_assets_directory(config_dir), NOW_PLAYING_FOLDER)
        for leftover in covers.glob(f"{STAGED_PREFIX}*{STAGED_SUFFIX}"):
            with contextlib.suppress(OSError):
                leftover.unlink()


def _names(track: TrackMetadata | None) -> tuple[str | None, ...] | None:
    return None if track is None else (track.title, track.artist, track.album)


def _delete_covers(withdrawn: list[StagedAsset], paths: list[str]) -> None:
    """Delete covers that were taken away, and the thumbnails of these paths."""
    for cover in withdrawn:
        cover.discard()
    for path in paths:
        invalidate_thumbnails(path)


@dataclass
class PreparedArtwork:
    """A cover whose file and gradients are ready. It shows once published;
    until then its file is private (None: the live file is this cover)."""

    reference: ArtworkReference
    staged: StagedAsset | None = None

    def discard(self) -> None:
        if self.staged:
            self.staged.discard()


# How far a client's own extrapolation may drift, in seconds, before it is sent
# a fresh anchor. While playing, some drift is expected and harmless - the
# threshold only needs to catch a seek, not track the position exactly. While
# paused the position should not move at all, so a smaller change already means
# the user scrubbed. Both are deliberately loose: a tighter bound would emit on
# ordinary jitter and turn an event-driven feed into a de facto poll.
_POSITION_DRIFT_PLAYING = 2.0
_POSITION_DRIFT_PAUSED = 1.0


class NowPlayingService:
    """Provider-neutral Now Playing state manager.

    Attributes:
        ledfx: Reference to the LedFxCore instance.
        state: Current NowPlayingState.
    """

    def __init__(self, ledfx):
        self._ledfx = ledfx
        self._state = NowPlayingState()

        _remove_leftover_covers(getattr(ledfx, "config_dir", None))

        # Last timing anchor handed to clients, so we can tell whether one
        # extrapolating from it would still be right. See _timing_diverged.
        self._emitted_position: float | None = None
        self._emitted_timestamp: float | None = None
        self._emitted_playing: bool | None = None
        # The track that the cover in the state was published for.
        self._cover_of: tuple[str | None, ...] | None = None

        # Load persisted configuration
        self._config = ledfx.config.now_playing.model_dump()

        # Apply gradient settings from config
        grad_cfg = self._config["gradient"]
        self._gradient_enabled = grad_cfg["enabled"]
        self._gradient_virtual_ids: list[VirtualIdStr] = list(grad_cfg["virtual_ids"])
        self._state.selected_gradient_variant = grad_cfg["variant"]

        # Album-art resolver (async, non-blocking)
        self._art_resolver = AlbumArtResolver(
            providers=[MusicBrainzArtProvider()],
            service=self,
            loop=ledfx.loop,
        )

        _LOGGER.info("Now Playing Service initialized")

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_metadata(self, source_id: str, metadata: TrackMetadata) -> bool:
        """Update current track metadata from a provider.

        Args:
            source_id: Provider identifier (e.g. "sendspin").
            metadata: Normalized track metadata.

        Returns:
            True if a track change was detected, False otherwise.
        """
        assert_loop_thread(self._ledfx.loop)
        now = time.time()
        metadata.updated_at = now

        # Determine if this is a new track
        track_changed = self._detect_track_change(metadata)

        # Activate source on first metadata, or if a higher-priority source
        # pre-empts the current active source.
        incoming_priority = _SOURCE_PRIORITY.get(source_id, 0)
        active_priority = _SOURCE_PRIORITY.get(self._state.active_source_id or "", 0)
        if self._state.active_source_id is None:
            self._state.active_source_id = source_id
            _LOGGER.info("Now Playing active source set to: %s", source_id)
        elif (
            source_id != self._state.active_source_id
            and incoming_priority > active_priority
        ):
            _LOGGER.info(
                "Now Playing source pre-empted: %s -> %s (priority %d > %d)",
                self._state.active_source_id,
                source_id,
                incoming_priority,
                active_priority,
            )
            self._state.active_source_id = source_id
            # Cancel any in-flight resolver work started for the old source.
            self._art_resolver.cancel_pending()

        # Only update state if this provider is the active source
        if source_id != self._state.active_source_id:
            _LOGGER.debug(
                "Ignoring metadata from inactive source: %s (active: %s)",
                source_id,
                self._state.active_source_id,
            )
            return False

        self._state.metadata = metadata
        self._state.updated_at = now

        # Only fire the metadata event when content-carrying fields change;
        # position-only ticks (progress updates) are not worth broadcasting.
        if track_changed or self._metadata_content_changed(metadata):
            self._fire_event(
                NowPlayingMetadataChangedEvent(source_id, metadata.to_dict())
            )

        if track_changed:
            _LOGGER.info(
                "Track changed: %s - %s - %s",
                metadata.artist or "Unknown artist",
                metadata.title or "Unknown title",
                metadata.album or "Unknown album",
            )
            self._fire_event(
                NowPlayingTrackChangedEvent(
                    source_id, metadata.title, metadata.artist, metadata.album
                )
            )
            self._apply_track_text_to_virtuals()
            self._emit_song_detected()
            if source_id not in _SOURCES_WITH_OWN_ARTWORK:
                self._art_resolver.on_track_changed(metadata)
        elif self._timing_diverged(metadata):
            # Same track, but a client extrapolating from the last anchor would
            # now be wrong - a seek, a pause, or a resume. Send a correction.
            self._emit_song_detected()

        return track_changed

    def _timing_diverged(self, metadata: TrackMetadata) -> bool:
        """Whether clients need a fresh timing anchor for the current track.

        Clients advance position themselves from ``(position, timestamp)``, so
        a track playing straight through needs no updates at all - their own
        arithmetic stays correct. Only report divergence, which makes the
        traffic proportional to how wrong they are rather than to song length.
        """
        if metadata.position is None:
            # No position to correct (MPRIS sends none), but clients still
            # need to hear that playback paused or resumed.
            return (
                metadata.playing is not None
                and self._emitted_playing is not None
                and metadata.playing != self._emitted_playing
            )

        # First anchor, or playback state flipped (play/pause/stop).
        if self._emitted_position is None or self._emitted_timestamp is None:
            return True
        if bool(metadata.playing) != bool(self._emitted_playing):
            return True

        if not metadata.playing:
            # Paused: the client's position is frozen, so any real movement
            # is a seek.
            return (
                abs(metadata.position - self._emitted_position) > _POSITION_DRIFT_PAUSED
            )

        # By the clock on the wall, as clients count: when that is set, they
        # need a new anchor too.
        predicted = self._emitted_position + (time.time() - self._emitted_timestamp)
        return abs(metadata.position - predicted) > _POSITION_DRIFT_PLAYING

    def request_album_art_lookup(self, source_id: str) -> None:
        """Look the current track's cover up after all: its source is one of
        _SOURCES_WITH_OWN_ARTWORK, and the player had none."""
        assert_loop_thread(self._ledfx.loop)
        metadata = self._state.metadata
        if source_id != self._state.active_source_id or metadata is None:
            return
        self._art_resolver.on_track_changed(metadata)

    def cancel_album_art_lookup(self) -> None:
        """Stop looking: the player had the current track's cover after all."""
        assert_loop_thread(self._ledfx.loop)
        self._art_resolver.cancel_pending()

    def set_artwork_url(
        self,
        source_id: str,
        url: str,
        content_type: str | None = None,
        artwork_hash: str | None = None,
    ) -> bool:
        """Set artwork from a URL, download it, and extract gradients.

        Downloads the image, saves it as a single ``now_playing.{ext}``
        file (overwriting any previous artwork), and runs gradient
        extraction via the existing pipeline.

        Args:
            source_id: Provider identifier.
            url: URL to the artwork image.
            content_type: MIME type of the image.
            artwork_hash: Hash for change detection.

        Returns:
            True if artwork changed, False otherwise.
        """
        assert_loop_thread(self._ledfx.loop)
        if source_id != self._state.active_source_id:
            return False

        # Source is providing artwork directly — cancel any in-flight
        # MusicBrainz (or other resolver) lookup for the current track so it
        # cannot overwrite what the source already knows is correct.
        self._art_resolver.cancel_pending()

        # Detect artwork change
        current = self._state.artwork
        if current and current.url == url and current.hash == artwork_hash:
            return False

        # Download the image
        data, detected_content_type = self._download_image(url)
        if data is None or detected_content_type is None:
            _LOGGER.warning("Failed to download artwork from %s", url_for_log(url))
            return False

        if content_type is None:
            content_type = detected_content_type

        return self.set_artwork_bytes(
            source_id, data, content_type, artwork_hash, url=url
        )

    def set_artwork_bytes(
        self,
        source_id: str,
        data: bytes,
        content_type: str,
        artwork_hash: str | None = None,
        *,
        url: str | None = None,
    ) -> bool:
        """Set artwork from raw image bytes.

        Saves the bytes as a single ``now_playing.{ext}`` file
        (overwriting any previous artwork) and runs gradient extraction.

        Args:
            source_id: Provider identifier.
            data: Raw image bytes.
            content_type: MIME type of the image.
            artwork_hash: Hash for change detection. If None, computed from data.
            url: Original URL when downloaded asynchronously by a provider.

        Returns:
            True if artwork changed, False otherwise.
        """
        assert_loop_thread(self._ledfx.loop)
        if source_id != self._state.active_source_id:
            return False

        artwork = self.prepare_artwork(source_id, data, content_type, url, artwork_hash)
        return artwork is not None and self.publish_artwork(artwork)

    def prepare_artwork(
        self,
        source_id: str,
        data: bytes,
        content_type: str,
        url: str | None = None,
        artwork_hash: str | None = None,
    ) -> PreparedArtwork | None:
        """Do a cover's file and image work, which changes nothing yet: publish
        or discard the result. Safe from any thread; it blocks on the disk."""
        if artwork_hash is None:
            artwork_hash = hashlib.sha256(data).hexdigest()[:16]
        config_dir = getattr(self._ledfx, "config_dir", None)
        if not config_dir:
            return None
        relative_path = self._get_artwork_relative_path(content_type)
        valid, artwork_path, error = resolve_safe_asset_path(
            config_dir, relative_path, create_dirs=True
        )
        if not valid or not artwork_path:
            _LOGGER.warning("Invalid artwork path: %s", error)
            return None
        current = self._state.artwork
        if (
            current
            and current.source_id == source_id
            and current.cache_key == artwork_path
            and current.hash == artwork_hash
        ):
            # The assets API can delete or replace the live file independently
            # of our in-memory reference. Only skip staging an intact asset.
            try:
                with open(artwork_path, "rb") as cached:
                    if cached.read(len(data) + 1) == data:
                        return PreparedArtwork(replace(current, url=url))
            except OSError:
                pass
            # Repair the backing file without re-extracting the palette:
            # extraction includes timing data and would emit a spurious change.
            repaired = self._stage_cover(config_dir, relative_path, data)
            if repaired is None:
                return None
            return PreparedArtwork(replace(current, url=url), repaired)
        staged = self._stage_cover(config_dir, relative_path, data)
        if staged is None:
            return None
        width, height = None, None
        try:
            with Image.open(io.BytesIO(data)) as img:
                width, height = img.size
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("Could not read image dimensions: %s", exc)
        gradients = None
        try:
            gradients = dict(extract_gradient_metadata(staged.private_path))
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("Gradient extraction failed: %s", exc)
        reference = ArtworkReference(
            source_id=source_id,
            url=url,
            cache_key=artwork_path,
            asset_path=relative_path,
            content_type=content_type,
            hash=artwork_hash,
            width=width,
            height=height,
            gradients=gradients,
        )
        return PreparedArtwork(reference, staged)

    @staticmethod
    def _stage_cover(
        config_dir: str, relative_path: str, data: bytes
    ) -> StagedAsset | None:
        try:
            return stage_asset(config_dir, relative_path, data, allow_overwrite=True)
        except (LedFxError, OSError) as exc:
            _LOGGER.error("Failed to save artwork via asset system: %s", exc)
            return None

    def publish_artwork(
        self, prepared: PreparedArtwork, *, activate: bool = False
    ) -> bool:
        """Commit a prepared cover and notify consumers on the owning loop."""
        assert_loop_thread(self._ledfx.loop)
        artwork = prepared.reference
        source_id = artwork.source_id
        try:
            active = self._state.active_source_id
            if source_id != active and (
                not activate
                or _SOURCE_PRIORITY.get(source_id, 0)
                <= _SOURCE_PRIORITY.get(active or "", 0)
            ):
                return False
            if prepared.staged:
                prepared.staged.publish()
                self._ledfx.assets.say_changed(prepared.staged.relative_path)
            elif not self._state.artwork or self._state.artwork.hash != artwork.hash:
                return False
        except OSError as exc:
            _LOGGER.warning("Failed to publish artwork: %s", exc)
            return False
        finally:
            prepared.discard()
        did_fit = self._cover_fits_track()
        self._cover_of = _names(self._state.metadata)
        if artwork == self._state.artwork:
            if not did_fit:
                self._emit_song_detected()  # the last track's cover is this one's
            return False
        if source_id != active:
            # An early channel frame may pre-empt a platform provider only
            # once its bytes are live. Failed writes leave its resolver alone.
            self.set_metadata(source_id, TrackMetadata(source_id=source_id))
        self._state.artwork = artwork
        self._state.updated_at = time.time()
        self._update_current_gradient()
        self._apply_album_art_to_virtuals()
        # Artwork often resolves after the track event (MusicBrainz lookup), so
        # re-emit to deliver the thumbnail the first event could not carry.
        self._emit_song_detected()

        _LOGGER.info(
            "Artwork bytes updated from %s (hash: %s)", source_id, artwork.hash
        )
        self._fire_event(
            NowPlayingArtworkChangedEvent(source_id, self._state.artwork.to_dict())
        )
        return True

    def clear_artwork(self, source_id: str) -> None:
        """Clear artwork for the active source without resetting track metadata.

        Called when a source explicitly signals that artwork is no longer
        available (e.g. Sendspin sets artwork_url to None).

        Args:
            source_id: Provider identifier.
        """
        assert_loop_thread(self._ledfx.loop)
        if self._state.active_source_id != source_id:
            return
        if self._state.artwork is None:
            return
        self._art_resolver.cancel_pending()
        self._state.artwork = None
        self._state.updated_at = time.time()
        self._update_current_gradient()
        _LOGGER.info("Artwork cleared by %s", source_id)
        self._fire_event(NowPlayingArtworkChangedEvent(source_id, {}))

    def clear(self, source_id: str) -> None:
        """Clear state for a provider.

        If the cleared provider is the active source, resets all state.

        Args:
            source_id: Provider identifier to clear.
        """
        assert_loop_thread(self._ledfx.loop)
        if self._state.active_source_id == source_id:
            _LOGGER.info("Clearing Now Playing state for active source: %s", source_id)
            prev_variant = self._state.selected_gradient_variant
            self._state = NowPlayingState(selected_gradient_variant=prev_variant)
            self._art_resolver.forget_track()
            self._fire_event(NowPlayingClearedEvent(source_id))
        else:
            _LOGGER.debug(
                "Clear requested for inactive source: %s (active: %s)",
                source_id,
                self._state.active_source_id,
            )

    def purge(self) -> None:
        """Drop the track of a player on this computer, and the cover on disk:
        somebody who turns a privacy switch off does not expect the last cover
        to stay. What a Sendspin server shows is not behind the switch, so it
        stays, with its cover."""
        assert_loop_thread(self._ledfx.loop)
        active = self._state.active_source_id
        if active in _SWITCHED_SOURCES:
            self.clear(active)
        elif active is not None and self._shows_a_players_cover():
            # A Sendspin track without a cover still has the player's.
            self.clear_artwork(active)
        config_dir = getattr(self._ledfx, "config_dir", None)
        if not config_dir:
            return
        shown = self._state.artwork
        shown_name = Path(shown.cache_key).name if shown and shown.cache_key else None
        paths = [
            f"{NOW_PLAYING_FOLDER}/{NOW_PLAYING_COVER}{extension}"
            for extension in _EXTENSION_MAP.values()
            if f"{NOW_PLAYING_COVER}{extension}" != shown_name
        ]
        # Out of reach now, so that turning the switch on again can't have its
        # new cover deleted. The rest is left to a thread: a disk can be slow.
        withdrawn: list[StagedAsset] = []
        for path in paths:
            try:
                cover = withdraw_asset(config_dir, path)
            except OSError as exc:
                _LOGGER.error("Could not remove cached artwork %s: %s", path, exc)
                continue
            if cover is not None:
                withdrawn.append(cover)
                self._ledfx.assets.say_changed(path, "removed")
        self._ledfx.loop.run_in_executor(None, _delete_covers, withdrawn, paths)

    def _cover_fits_track(self) -> bool:
        """Whether the cover in the state is the current track's. A player's new
        track comes before its cover. A Sendspin server says itself when a
        cover no longer holds, and may send it before the track."""
        artwork = self._state.artwork
        source_id = self._state.active_source_id
        if artwork is None or artwork.source_id != source_id:
            return False
        if source_id not in _SWITCHED_SOURCES:
            return True
        return self._cover_of == _names(self._state.metadata)

    def _shows_a_players_cover(self) -> bool:
        artwork = self._state.artwork
        return artwork is not None and artwork.source_id in _SWITCHED_SOURCES

    def get_current(self) -> NowPlayingState:
        """Return the current Now Playing state.

        Returns:
            The current NowPlayingState instance.
        """
        return self._state

    @property
    def gradient_enabled(self) -> bool:
        """Whether gradient application to virtuals is enabled."""
        return self._gradient_enabled

    @gradient_enabled.setter
    def gradient_enabled(self, value: bool) -> None:
        assert_loop_thread(self._ledfx.loop)
        self._gradient_enabled = bool(value)

    @property
    def gradient_virtual_ids(self) -> list[VirtualIdStr]:
        """Virtual IDs to target. Empty list means all virtuals."""
        return list(self._gradient_virtual_ids)

    @gradient_virtual_ids.setter
    def gradient_virtual_ids(self, value: list[VirtualIdStr]) -> None:
        assert_loop_thread(self._ledfx.loop)
        self._gradient_virtual_ids = list(value)

    @property
    def config(self) -> dict:
        """Return the current validated configuration dict."""
        return dict(self._config)

    def update_config(self, new_config: dict) -> dict:
        """Validate, apply and persist a new configuration.

        Merges *new_config* with the current configuration, validates
        the result against :class:`NowPlayingConfig`, applies
        the settings to the service, and saves to disk.

        Args:
            new_config: Partial or full configuration dict.

        Returns:
            The validated, complete configuration dict.

        Raises:
            pydantic.ValidationError: If validation fails.
        """
        assert_loop_thread(self._ledfx.loop)
        # Merge: new values override current, then validate
        merged = {**self._config}
        for section in ("gradient", "track_text", "album_art"):
            if section in new_config:
                value = new_config[section]
                # Not an object: left as is for validation to report.
                merged[section] = (
                    {**merged.get(section, {}), **value}
                    if isinstance(value, dict)
                    else value
                )

        validated = NowPlayingConfig.model_validate(merged).model_dump()
        changed = validated != self._config
        self._config = validated

        # Apply gradient settings
        grad_cfg = validated["gradient"]
        self._gradient_enabled = grad_cfg["enabled"]
        self._gradient_virtual_ids = list(grad_cfg["virtual_ids"])

        old_variant = self._state.selected_gradient_variant
        self._state.selected_gradient_variant = grad_cfg["variant"]

        # Re-resolve gradient if variant changed
        if grad_cfg["variant"] != old_variant:
            self._update_current_gradient()

        # Persist to core config
        self._persist_config()
        if changed:
            self._fire_event(ResourceChangedEvent(Resource.NOW_PLAYING, None))

        return dict(validated)

    def _persist_config(self) -> None:
        """Persist the now_playing config section to disk."""
        self._ledfx.config.now_playing = NowPlayingConfig.model_validate(self._config)
        self._ledfx.config_store.request_save()

    def album_gradient_enabled(self) -> bool:
        """Safe mode suppresses explicit album overlays as well as automation."""
        return not self._ledfx.virtuals.is_config_read_only()

    def apply_gradient_to_virtuals(self) -> int:
        """Apply the current gradient to the target virtuals' running effects.

        Goes through :meth:`~ledfx.virtuals.VirtualManager.apply_global_config`, which
        resolves the gradient, samples its colours and saves. Configured ids
        that no longer exist are dropped; an empty list means every virtual.
        A refusal or failure is logged and answers 0: this runs from event
        handlers, which must not raise.

        Returns:
            The number of effects successfully updated.
        """
        assert_loop_thread(self._ledfx.loop)
        gradient_str = self._state.current_gradient
        if not gradient_str:
            return 0

        virtuals = self._ledfx.virtuals

        # Explicit picker choices override global automation. Album effects
        # sample current_gradient directly, preserving the manual fallback.
        targets = {
            v.id: v.active_effect
            for v in virtuals.values()
            if (not self._gradient_virtual_ids or v.id in self._gradient_virtual_ids)
        }
        try:
            with self._ledfx.events.automated():
                result = virtuals.apply_global_config(
                    GlobalEffectUpdate(gradient=gradient_str),
                    list(targets),
                    auto_targets=targets,
                )
        except SafeMode:
            _LOGGER.debug("Now Playing gradient not applied: safe mode")
            return 0
        except (Invalid, NotFound, Conflict) as exc:
            _LOGGER.warning("Failed to apply Now Playing gradient: %s", exc)
            return 0
        except Exception:
            _LOGGER.exception("Failed to apply Now Playing gradient")
            return 0

        _LOGGER.info("Applied Now Playing gradient to %d effect(s)", result.updated)
        return result.updated

    def _is_audio_active(self) -> bool:
        """Return True if the audio stream is active, False otherwise."""
        return self._ledfx.audio_service.stream_active

    def _apply_track_text_to_virtuals(self) -> int:
        """Apply current track info as a Texter effect on target virtuals.

        Uses :meth:`~ledfx.virtuals.VirtualManager.set_effect` with the ``fallback``
        parameter for temporary display.  When ``track_text.duration`` is 0,
        the effect stays until something replaces it (no restore timer). It
        is never stored, so a restart brings back the virtual's own effect.

        Gate conditions (all must hold):

        * ``track_text.enabled`` is ``True``
        * ``track_text.virtual_ids`` is non-empty
        * ``self._state.metadata`` is set
        * Audio stream is active

        Returns:
            Number of virtuals successfully updated.
        """

        if not self._is_audio_active():
            return 0

        track_text_cfg = self._config["track_text"]

        if not track_text_cfg["enabled"]:
            return 0

        virtual_ids = track_text_cfg["virtual_ids"]
        if not virtual_ids:
            return 0

        metadata = self._state.metadata
        if not metadata:
            return 0

        # Build display string — normalise away YouTube/video noise first
        artist = normalise_artist(metadata.artist)
        title = normalise_title(metadata.title, artist)
        album = normalise_album(metadata.album) or ""

        parts = [artist, album, title]
        text = " - ".join(p for p in parts if p)
        if not text:
            text = "Now Playing"

        duration = track_text_cfg["duration"]
        preset_name = track_text_cfg.get("preset", "")

        effect_config: dict[str, object] = {}
        if preset_name:
            preset_config = resolve_preset(
                TRACK_TEXT_EFFECT_TYPE,
                preset_name,
                user_presets=self._ledfx.config.user_presets,
                effects=self._ledfx.effects,
            )
            if preset_config is not None:
                effect_config = preset_config

        effect_config["text"] = text
        return self._set_effect_on_virtuals(
            virtual_ids, TRACK_TEXT_EFFECT_TYPE, effect_config, duration, "track text"
        )

    def _apply_album_art_to_virtuals(self) -> int:
        """Apply current album artwork as an Image effect on target virtuals.

        Uses :meth:`~ledfx.virtuals.VirtualManager.set_effect` with the ``fallback``
        parameter for temporary display.  When ``album_art.duration`` is 0,
        the effect stays until something replaces it (no restore timer). It
        is never stored, so a restart brings back the virtual's own effect.

        Gate conditions (all must hold):

        * ``album_art.enabled`` is ``True``
        * ``album_art.virtual_ids`` is non-empty
        * ``self._state.artwork.cache_key`` is set
        * Audio stream is active

        Returns:
            Number of virtuals successfully updated.
        """
        if not self._is_audio_active():
            return 0

        album_art_cfg = self._config["album_art"]

        if not album_art_cfg["enabled"]:
            return 0

        virtual_ids = album_art_cfg["virtual_ids"]
        if not virtual_ids:
            return 0

        artwork = self._state.artwork
        if not artwork or not artwork.cache_key:
            return 0

        duration = album_art_cfg["duration"]

        # Start from the built-in "artwork" preset so settings like bilinear
        # and test are pre-configured, then override image_source with the
        # actual artwork path.
        artwork_preset_config = resolve_preset(
            ALBUM_ART_EFFECT_TYPE,
            "artwork",
            user_presets=self._ledfx.config.user_presets,
            effects=self._ledfx.effects,
            category="ledfx_presets",
        )
        effect_config = artwork_preset_config or {}
        effect_config["image_source"] = artwork.cache_key
        return self._set_effect_on_virtuals(
            virtual_ids, ALBUM_ART_EFFECT_TYPE, effect_config, duration, "album art"
        )

    def _set_effect_on_virtuals(
        self,
        virtual_ids: list[VirtualIdStr],
        type_id: str,
        effect_config: dict[str, object],
        duration: float,
        label: str,
    ) -> int:
        """Start one effect on each listed virtual through the manager (for
        *duration* seconds, or until replaced when it is 0), without storing
        it or saving the config. A virtual that is gone or refuses the effect
        is logged and skipped; so are all of them in safe mode. Returns how
        many took it."""
        virtuals = self._ledfx.virtuals
        try:
            config = self._ledfx.effects.validate_config(type_id, effect_config)
        except ValidationError as exc:
            _LOGGER.warning("Now Playing %s: invalid effect config: %s", label, exc)
            return 0

        updated = 0
        for virtual_id in virtual_ids:
            if virtuals.get(virtual_id) is None:
                _LOGGER.warning(
                    "Now Playing %s: virtual %r not found, skipping",
                    label,
                    virtual_id,
                )
                continue
            try:
                with self._ledfx.events.automated():
                    virtuals.set_effect(
                        virtual_id,
                        type_id,
                        config,
                        fallback=None if duration == 0 else float(duration),
                        store=False,
                    )
                updated += 1
            except SafeMode:
                _LOGGER.debug("Now Playing %s not applied: safe mode", label)
                return updated
            except (Invalid, NotFound, Conflict) as exc:
                _LOGGER.warning(
                    "Now Playing %s: virtual %s refused the effect: %s",
                    label,
                    virtuals.log_name(virtual_id),
                    exc,
                )
            except Exception:
                _LOGGER.exception(
                    "Now Playing %s: failed to set effect on virtual %s",
                    label,
                    virtuals.log_name(virtual_id),
                )

        _LOGGER.info("Applied Now Playing %s to %d virtual(s)", label, updated)
        return updated

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _metadata_content_changed(self, new_metadata: TrackMetadata) -> bool:
        """Return True if any content-carrying field (not position) changed."""
        current = self._state.metadata
        if current is None:
            return True
        return (
            current.title != new_metadata.title
            or current.artist != new_metadata.artist
            or current.album != new_metadata.album
            or current.artwork_url != new_metadata.artwork_url
        )

    def _detect_track_change(self, new_metadata: TrackMetadata) -> bool:
        """Compare new metadata against current to detect track changes.

        A track change is detected when the track identity tuple differs.
        Position-only updates are not considered track changes.

        Args:
            new_metadata: Incoming metadata to compare.

        Returns:
            True if the track identity changed.
        """
        current = self._state.metadata
        if current is None:
            return True

        return current.track_identity() != new_metadata.track_identity()

    def _fire_event(self, event) -> None:
        """Fire an event if the events system is available.

        Gracefully no-ops if events is not yet initialized (e.g. during testing).
        """
        if hasattr(self._ledfx, "events"):
            self._ledfx.events.fire_event(event)

    def _emit_song_detected(self) -> None:
        """Re-publish current track info as a SongDetectedEvent.

        The frontend has a long-standing consumer chain hanging off
        ``song_detected`` (currentTrack, album art, the texter/gradient/image
        auto-apply hooks). Emitting it here lets the Now Playing providers feed
        that chain directly, instead of it only ever being driven by the
        external song-detector process.

        Playback timing is best-effort and passed straight through from whatever
        the provider already had: nothing polls for it. ``timestamp`` is the
        moment this snapshot was taken, which is what the frontend extrapolates
        position from - so a single accurate sample per track carries it until
        the next event, and goes stale after a seek or pause.

        When a provider supplies nothing, the fields stay ``None`` and the
        frontend simply never calls ``setPositionData``, leaving
        position-dependent features inactive rather than driven by fiction.
        """
        metadata = self._state.metadata
        if not metadata or not metadata.title:
            return

        # The frontend gets the cover from /api/assets/download, which takes a
        # path in the assets folder. The last track's cover is not sent for
        # this one.
        artwork = self._state.artwork
        thumbnail = None
        if artwork and self._cover_fits_track():
            thumbnail = artwork.asset_path

        # Only anchor a timestamp when there is actually timing to anchor -
        # the frontend keys its interpolation off position + timestamp, and a
        # timestamp without a position anchors nothing. Anchor it to when the
        # position was sampled, not to now: artwork re-emits this seconds later,
        # and pairing the old position with a fresh time rewinds the client.
        timestamp = metadata.updated_at if metadata.position is not None else None

        # Remember what clients were told, so _timing_diverged can judge
        # whether their extrapolation from it has gone stale.
        self._emitted_position = metadata.position
        self._emitted_timestamp = timestamp
        self._emitted_playing = bool(metadata.playing)

        _LOGGER.debug(
            "song_detected: %s pos=%s playing=%s art=%s",
            metadata.title,
            None if metadata.position is None else round(metadata.position, 1),
            metadata.playing,
            bool(thumbnail),
        )
        self._fire_event(
            SongDetectedEvent(
                title=metadata.title,
                artist=metadata.artist or "",
                album=metadata.album or "",
                thumbnail=thumbnail,
                position=metadata.position,
                duration=metadata.duration,
                playing=bool(metadata.playing),
                timestamp=timestamp,
            )
        )

    # ------------------------------------------------------------------
    # Artwork storage helpers
    # ------------------------------------------------------------------

    def _get_artwork_relative_path(self, content_type: str) -> str:
        """Return the relative asset path for the now-playing artwork file."""
        extension = _EXTENSION_MAP.get(content_type, ".jpg")
        return f"{NOW_PLAYING_FOLDER}/{NOW_PLAYING_COVER}{extension}"

    def _download_image(self, url: str) -> tuple[bytes, str] | tuple[None, None]:
        """Download an image from *url* with security validation.

        Returns:
            Tuple of (data_bytes, content_type) or (None, None) on failure.
        """
        if not is_allowed_image_extension(url):
            _LOGGER.warning("URL has invalid image extension: %s", url_for_log(url))
            return None, None

        is_safe, error_msg = validate_url_safety(url, allow_private=True)
        if not is_safe:
            _LOGGER.warning(
                "URL blocked for security: %s - %s",
                url_for_log(url),
                error_msg,
            )
            return None, None

        try:
            req = build_browser_request(url)
            with safe_urlopen_within(
                ARTWORK_DOWNLOAD_SECONDS, req, allow_private=True
            ) as resp:
                content_length = resp.headers.get("Content-Length")
                if content_length and int(content_length) > MAX_IMAGE_SIZE_BYTES:
                    _LOGGER.warning("Artwork too large: %s bytes", content_length)
                    return None, None

                data = resp.read(MAX_IMAGE_SIZE_BYTES + 1)
                content_type = resp.headers.get("Content-Type", "image/jpeg")

            if len(data) > MAX_IMAGE_SIZE_BYTES:
                _LOGGER.warning("Artwork exceeded size limit during download")
                return None, None

            content_type = content_type.split(";")[0].strip().lower()

            # Validate the downloaded image
            try:
                img = Image.open(io.BytesIO(data))
                if not validate_pil_image(img):
                    _LOGGER.warning(
                        "Downloaded image failed validation: %s",
                        url_for_log(url),
                    )
                    return None, None
            except Exception:  # noqa: BLE001
                _LOGGER.warning(
                    "Downloaded data is not a valid image: %s",
                    url_for_log(url),
                )
                return None, None

            return data, content_type
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning(
                "Failed to download artwork from %s: %s",
                url_for_log(url),
                error_for_log(exc),
            )
            return None, None

    def _update_current_gradient(self) -> None:
        """Resolve ``current_gradient`` from artwork gradients and the
        selected variant. Fires NowPlayingGradientChangedEvent on change."""
        artwork = self._state.artwork
        old_gradient = self._state.current_gradient

        if not artwork or not artwork.gradients:
            self._state.current_gradient = None
        else:
            variant = self._state.selected_gradient_variant
            variant_data = artwork.gradients.get(variant)
            if variant_data and "gradient" in variant_data:
                self._state.current_gradient = variant_data["gradient"]
            else:
                self._state.current_gradient = None

        if self._state.current_gradient != old_gradient:
            source_id = self._state.active_source_id or "unknown"
            self._fire_event(
                NowPlayingGradientChangedEvent(
                    source_id,
                    self._state.current_gradient,
                    self._state.selected_gradient_variant,
                )
            )

            # Apply gradient to target virtuals if enabled
            if self._gradient_enabled and self._state.current_gradient:
                self.apply_gradient_to_virtuals()
