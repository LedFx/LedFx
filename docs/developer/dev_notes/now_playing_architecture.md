# LedFx Now Playing Service — Implementation Reference

## Purpose

A centralised **Now Playing Service** that receives real-time media metadata from external providers and uses it to drive LedFx visuals automatically.

Provides a single internal source of truth for:

- current track metadata
- current album artwork
- artwork-derived gradients
- temporary or permanent track-text display
- temporary or permanent album-art display
- provider-neutral events

There are five providers: **Sendspin**, **Spotify** (through Soloist), **Music Assistant**, **SMTC** (Windows System Media Transport Controls) and **MPRIS** (Linux, see [Linux Now Playing](linux_now_playing.md)). The last two run only while `now_playing_enabled` is on; `core.reconcile_now_playing_runtime()` starts and stops them. The service and the core name no provider: see [Adding a source](#adding-a-source).

---

## Module Layout

```
ledfx/nowplaying/
    __init__.py                  # exposes NowPlayingService
    models.py                    # TrackMetadata, ArtworkReference, NowPlayingState
    normalise.py                 # YouTube/channel-name metadata normalisation
    service.py                   # NowPlayingService
    sources.py                   # Source: what a source says of itself
    album_art/
        __init__.py
        base.py                  # AlbumArtProvider ABC
        resolver.py              # AlbumArtResolver (async, non-blocking)
        musicbrainz.py           # MusicBrainzArtProvider (MusicBrainz + Cover Art Archive)
    providers/
        __init__.py              # lists the sources; local_players() for the core
        sendspin.py              # SendspinNowPlayingProvider
        soloist.py               # SoloistProvider (Spotify)
        music_assistant.py       # MusicAssistantProvider
        smtc.py                  # SMTCNowPlayingProvider (Windows only)
        mpris.py                 # MPRISNowPlayingProvider (Linux only)
```

Related files outside the package:

| File | Role |
|---|---|
| `ledfx/api/now_playing.py` | REST endpoint `GET/PUT /api/now-playing` |
| `ledfx/events.py` | 5 Now Playing event types |
| `ledfx/color.py` | `build_gradient_config()` helper |
| `ledfx/virtuals.py` | `VirtualManager.apply_global_config()` / `VirtualManager.set_effect()` (the service goes through the manager) |
| `ledfx/core.py` | instantiates `NowPlayingService` as `ledfx.now_playing`; starts and stops the providers of `local_players()` |
| `ledfx/sendspin/stream.py` | creates `SendspinNowPlayingProvider` on connect |
| `ledfx/integrations/spotify.py` | connects to Soloist, and hands its messages to `SoloistProvider` |
| `ledfx/integrations/music_assistant.py` | connects to Music Assistant, and hands its messages to `MusicAssistantProvider` |

---

## Data Models (`ledfx/nowplaying/models.py`)

### TrackMetadata

```python
@dataclass
class TrackMetadata:
    source_id: str
    title: Optional[str] = None
    artist: Optional[str] = None
    album: Optional[str] = None
    track_id: Optional[str] = None
    artwork_url: Optional[str] = None
    artwork_hash: Optional[str] = None
    position: Optional[float] = None
    duration: Optional[float] = None
    playing: Optional[bool] = None
    updated_at: Optional[float] = None
```

`position`, `duration` and `playing` are what the provider had when it reported; nothing polls for them. `position_now()` moves the position on from when the `TrackMetadata` was made, so make it as soon as the position is read. v2 shows that one, and gets a notice only when a client that counts on by itself would be wrong (`_counts_wrong` in `service.py`). `track_identity()` returns `(title, artist, album, track_id)` — used for change detection.

### ArtworkReference

```python
@dataclass
class ArtworkReference:
    source_id: str
    url: Optional[str] = None
    cache_key: Optional[str] = None  # absolute path of saved asset
    content_type: Optional[str] = None
    hash: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    gradients: Optional[dict] = None  # keyed by variant name
```

### NowPlayingState

```python
@dataclass
class NowPlayingState:
    active_source_id: Optional[str] = None
    metadata: Optional[TrackMetadata] = None
    artwork: Optional[ArtworkReference] = None
    selected_gradient_variant: str = "led_punchy"
    current_gradient: Optional[str] = None
    updated_at: Optional[float] = None
```

---

## Service Configuration (`NowPlayingConfig`)

Persisted under `config["now_playing"]`.

```python
{
    "gradient": {
        "enabled": True,  # apply gradient to virtuals
        "variant": "led_punchy",  # led_safe | led_punchy | led_max
        "virtual_ids": [],  # [] = all virtuals
    },
    "track_text": {
        "enabled": False,
        "duration": 60,  # seconds (0–60); 0 = permanent
        "virtual_ids": [],
        "preset": "",  # texter2d preset id
    },
    "album_art": {
        "enabled": False,
        "duration": 10,  # seconds (0–60); 0 = permanent
        "virtual_ids": [],
    },
}
```

All sections are optional in `update_config()` — unspecified sections retain their current values.

---

## Source rank

Multiple providers may send metadata simultaneously. The `rank` that each source says of itself decides which one is active:

| Source | Rank |
|---|---|
| `sendspin` | 10 |
| `spotify` | 5 |
| `music_assistant` | 4 |
| `mpris` | 2 |
| `smtc` | 1 |

A new source pre-empts the current active source only if its rank is **strictly greater**. When a source of a higher rank takes over, any in-flight album-art resolver work is cancelled.

A source whose track is paused never pre-empts another. When the active one has been paused for `PAUSE_COUNTS_AFTER_S`, any that plays takes over; a shorter pause is a track that loads or buffers. When the paused one plays again, its rank counts again.

A source can have several players, as `mpris` has. Each is a source of its own to the service, with an id such as `mpris:1.42`, the same rank and its own cover. `source_of()` and `NowPlayingState.source` give the part before the colon, and events and both APIs show only that.

A source that names no track, such as a Sendspin server that is connected and silent, never pre-empts another, and gives way to any that names one. The service remembers what the other sources play: when the active one ends or falls silent, the one of them that plays and has the highest rank shows at once. With only paused ones left, nothing plays for `PAUSE_COUNTS_AFTER_S`, and then one of those shows: some players say between two songs that they are stopped. A paused one that comes when nothing showed before shows at once.

A source that doesn't show goes on as before: it tells of its track, publishes its cover and takes it off. The service keeps the last of each, and shows both together when the source's turn comes. `state_of(source_id)` is what a source has, whether it shows or waits.

---

## Public API (`NowPlayingService`)

```python
# Called by providers
service.set_metadata(source_id, metadata)        -> bool  # True if track changed
service.prepare_artwork(source_id, data, ...)    -> PreparedArtwork | None  # Any thread
service.publish_artwork(prepared)                -> bool  # True if the artwork on show changed
service.clear_artwork(source_id)                 -> None  # Clear artwork, keep track state
service.clear(source_id)                         -> None  # Clear all state for source

# Called by REST endpoint / core
service.get_current()                            -> NowPlayingState
service.state_of(source_id)                      -> NowPlayingState  # Its own, also while it waits
service.update_config(new_config)                -> dict  # raises vol.Invalid
service.apply_gradient_to_virtuals()             -> int   # count updated

# Properties
service.gradient_enabled                         -> bool
service.gradient_virtual_ids                     -> list[str]
service.config                                   -> dict
```

---

## Album Art Resolver

For sources that do not supply their own artwork (currently only `mpris`), the service delegates to `AlbumArtResolver` on each track change. The resolver:

1. Normalises the track key (artist, title, album) to avoid duplicate lookups.
2. Runs an async `MusicBrainzArtProvider` lookup against the MusicBrainz recording search API and Cover Art Archive (no auth required).
3. Prepares the cover in a thread (`service.prepare_artwork()`), then shows it on the event loop (`service.publish_artwork()`) if the track is still the same.

Sources with `brings_covers` (`sendspin` and `smtc`) do not trigger the resolver. SMTC asks for a lookup with `request_album_art_lookup()` when the player has no cover, or sent the wide thumbnail of a video, and ends it with `cancel_album_art_lookup()` when the player had one after all.

---

## Metadata Normalisation (`normalise.py`)

Before displaying track text on LEDs or querying MusicBrainz, metadata is cleaned through shared normalisation helpers that strip YouTube/channel noise:

- Artist: removes `- Topic`, `VEVO`, and channel-suffix words (Official, Music, Records…)
- Title: strips bracketed suffixes (`[Official Video]`, `(Lyrics)`, quality tags `[4K]`, remaster/version tags), unbracketed video suffixes, and artist-prefix segments YouTube prepends
- Album: placeholder passthrough (normalise_album returns None for uninformative values)

---

## Artwork Pipeline

```
Provider or resolver has the bytes of a cover. One from a URL passed
the checks of the URL, the size and the image.
    |
    v
prepare_artwork()  in a thread
    |  stage_asset(config_dir, "now_playing/now_playing.{ext}", data): a private file beside it
    |  extract_gradient_metadata(private file)  ->  { led_safe: ..., led_punchy: ..., led_max: ... }
    v
publish_artwork()
    |  renames the private file to {config_dir}/assets/now_playing/now_playing.{ext}
    v
ArtworkReference stored in NowPlayingState
    |
    v
_update_current_gradient()  ->  resolves current_gradient from selected variant
    |
    v
apply_gradient_to_virtuals()  (if gradient.enabled)
_apply_album_art_to_virtuals()  (if album_art.enabled and virtual_ids set)
    |
    v
NowPlayingArtworkChangedEvent fired
```

A single file is on show (`now_playing.{ext}`). Each track overwrites the previous artwork in-place. While a source waits, its cover is a private file beside it: a rename takes it away and brings it back. The switch "Players on LedFx's computer" deletes also the waiting covers that it rules. Preparing blocks on the disk and changes nothing yet, so the album art resolver and the Sendspin provider do it in a thread; publishing runs on the event loop.

---

## Track Change Pipeline

```
Provider calls set_metadata(source_id, metadata)
    |
    v
Source rank check (pre-empt, or keep for later)
    |
    v
_detect_track_change()  -- compares track_identity() tuple
    |
    v
NowPlayingMetadataChangedEvent fired  (suppressed for position-only ticks)
    |  (if track changed)
    v
NowPlayingTrackChangedEvent fired
_apply_track_text_to_virtuals()  (if track_text.enabled and virtual_ids set; audio must be active)
    |  (if the source has no brings_covers)
    v
AlbumArtResolver.on_track_changed(metadata)  ->  async MusicBrainz lookup
```

---

## Visual Application

### Gradient

`apply_gradient_to_virtuals()` calls `VirtualManager.apply_global_config()` with the gradient, which resolves it, samples the color groups, updates all matching active effects and persists the config. Configured ids that no longer exist are dropped; in safe mode nothing is applied.

Target scope: `gradient.virtual_ids` if non-empty, otherwise all virtuals.

### Track Text

Creates a `texter2d` effect using the optional `track_text.preset` as base config, then sets `text` to the normalised `"Artist - Album - Title"` string (see Metadata Normalisation above). Applied via `VirtualManager.set_effect(..., fallback=duration, store=False)`: the effect is never stored or saved, so a restart brings back the virtual's own effect. If `duration == 0` there is no restore timer and the effect stays until something replaces it. Track text is only applied when the audio stream is active.

### Album Art

Creates an `imagespin` effect seeded from the built-in `artwork` preset, with `image_source` set to `artwork.cache_key`. Applied via `VirtualManager.set_effect(..., fallback=duration, store=False)`: the effect is never stored or saved, so a restart brings back the virtual's own effect. If `duration == 0` there is no restore timer and the effect stays until something replaces it.

---

## Providers

### Sendspin (`ledfx/nowplaying/providers/sendspin.py`)

`SendspinNowPlayingProvider` is created by `SendspinAudioStream` and wired to the aiosendspin metadata callback.

Each message with metadata holds all there is to know of the track: a field that is `None` has no value. The provider forwards it as a `TrackMetadata` to the service. The listener gets `None` instead of a message when the server no longer tells what plays; the provider then clears its state.

Key behaviour:
- A new artwork URL is downloaded in a thread, unless the server streams the cover first; clearing the URL calls `now_playing.clear_artwork()`
- A streamed cover that LedFx can't use clears the one on show, and the track's URL gets its turn. A URL that is no use clears only a cover that came from the URL of another track: nothing says which track a streamed cover is for
- The position is that of the client (`current_track_position()`), which knows the server's clock. The first message after a connect can come before it does: `on_position()` brings the position then. A playback speed of 0 is a pause, and a length of 0 one that the server doesn't know
- `clear()` resets the provider's state and calls `now_playing.clear()`

Sendspin has `brings_covers` — the album-art resolver is never invoked for it.

### SMTC (`ledfx/nowplaying/providers/smtc.py`) — Windows only

`SMTCNowPlayingProvider` hooks into the Windows System Media Transport Controls via WinRT to receive passive, system-wide media session changes. It is one of the `local_players()` that `core.py` creates alongside `NowPlayingService`, and is started when `now_playing_enabled` is on.

Key behaviour:
- Subscribes to WinRT `CurrentSessionChanged` and `MediaPropertiesChanged` events
- Forwards title, artist, album as `TrackMetadata` to the service
- Parts the artist from the album for the Apple Music app, which sends "Artist — Album" as the artist; where a name leaves a doubt, the text stays as it is
- Attaches only to a session that reports an artist or a duration, so a game launcher does not take over
- Reads the player's cover and the playback timing in a worker thread; without a cover, the album-art resolver (MusicBrainz) looks for one
- Silently no-ops on non-Windows platforms

---

## Events (`ledfx/events.py`)

| Event type | Fired when |
|---|---|
| `NOW_PLAYING_TRACK_CHANGED` | Track identity changes |
| `NOW_PLAYING_METADATA_CHANGED` | Content-carrying metadata changes (suppressed for position-only ticks) |
| `NOW_PLAYING_ARTWORK_CHANGED` | Artwork stored and gradients extracted (also fired with empty dict on `clear_artwork`) |
| `NOW_PLAYING_GRADIENT_CHANGED` | `current_gradient` changes value |
| `NOW_PLAYING_CLEARED` | Active source clears |

---

## REST API (`ledfx/api/now_playing.py`)

**`GET /api/now-playing`**

Returns the full `NowPlayingState` dict plus `config`.

```json
{
  "active_source_id": "sendspin",
  "metadata": { "..." },
  "artwork": { "..." },
  "current_gradient": "linear-gradient(...)",
  "selected_gradient_variant": "led_punchy",
  "config": { "gradient": {}, "track_text": {}, "album_art": {} }
}
```

**`PUT /api/now-playing`**

Accepts a partial or full config dict. Merges with current config, validates it as a `NowPlayingConfig` (`ledfx/configuration/models.py`), persists to disk.

---

## Security

Artwork downloads are guarded by:

- `validate_url_safety()` — blocks private/loopback addresses by default
- Extension allow-list via `is_allowed_image_extension()`
- `MAX_IMAGE_SIZE_BYTES` read cap
- `validate_pil_image()` — rejects non-image payloads

Asset writes use `save_asset(..., allow_overwrite=True)` which enforces path containment within the config assets directory.

---

## Adding a source

A new source needs no change in `service.py` or `core.py`.

1. Add a module to `ledfx/nowplaying/providers/`, and list it in the `__init__.py` there. In it, say what LedFx has to know of the source:

   ```python
   SOURCE_ID = "radio"
   add_source(Source(SOURCE_ID, rank=3, brings_covers=True))
   ```

   `Source` in `ledfx/nowplaying/sources.py` explains each part.
2. On the event loop, call `ledfx.now_playing.set_metadata(SOURCE_ID, TrackMetadata(...))` with each change of the track, the position or the state, and `ledfx.now_playing.clear(SOURCE_ID)` when nothing plays any more or the connection ends.
3. For its covers there are three ways:
   - Without `brings_covers`, the album-art resolver looks for them, while the switch "Players on LedFx's computer" is on: that tells MusicBrainz what plays.
   - With the bytes in hand, prepare the cover with `prepare_off_the_loop()`, and show it with `now_playing.publish_artwork()`.
   - With an address, `CoverDownloads` in `ledfx/nowplaying/cover_downloads.py` gets the bytes. It makes one download at a time, and leaves an address that failed alone for a while.

   A source brings its cover also while another one shows: it waits until its track does.
4. Something has to start and stop it:
   - a source that people set up is part of an integration, as `ledfx/integrations/spotify.py`. `stay_connected()` in `ledfx/connecting.py` connects again each time the connection ends.
   - one that asks the system of LedFx's computer has `is_switched`, and is one of the `local_players()`. The core starts and stops those with the switch "Players on LedFx's computer".
