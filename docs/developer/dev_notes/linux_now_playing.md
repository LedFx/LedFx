# Linux Now Playing Provider — Design Reference

Primary implementation: `ledfx/nowplaying/providers/mpris.py`
Related architecture note: `docs/developer/dev_notes/now_playing_architecture.md`

---

## Purpose

This document describes the Linux now-playing design used by LedFx for future
maintenance and extension. It captures the current architecture and behavior
of the MPRIS provider rather than an implementation roadmap.

Linux now-playing integration is based on **MPRIS2** over session **D-Bus** and
feeds metadata/artwork into the provider-neutral `NowPlayingService`.

---

## Runtime Placement

Source ID: `"mpris"`
Source rank: `2` (`sendspin=10`, `spotify=5`, `mpris=2`, `smtc=1`), with `add_source()` in the provider's module
Platform guard: provider starts only when `sys.platform == "linux"`

Lifecycle contract:

```
start()   -> connect, subscribe, follow the players that are open
stop()    -> cancel tasks, remove handlers, disconnect bus
```

Core wiring:
- `MPRISNowPlayingProvider` is one of the `local_players()` that `ledfx/core.py` creates and starts/stops.
- `ledfx/nowplaying/service.py` source arbitration pre-empts sources of a lower rank.

---

## D-Bus / MPRIS Model

```
Session bus names       : org.mpris.MediaPlayer2.<PlayerName>
Object path             : /org/mpris/MediaPlayer2
Player interface        : org.mpris.MediaPlayer2.Player
Properties interface    : org.freedesktop.DBus.Properties
Bus daemon interface    : org.freedesktop.DBus
```

Key signals consumed:
- `NameOwnerChanged` on `org.freedesktop.DBus` for player appear/disappear
- `PropertiesChanged` on `org.freedesktop.DBus.Properties` for player metadata updates

Key properties consumed from `org.mpris.MediaPlayer2.Player`:
- `PlaybackStatus`
- `Metadata`

Metadata mappings:
- `xesam:title` -> `TrackMetadata.title`
- `xesam:artist` (array) -> first element -> `TrackMetadata.artist`
- `xesam:album` -> `TrackMetadata.album`
- `mpris:trackid` -> `TrackMetadata.track_id`
- `mpris:artUrl` -> routed through artwork pipeline

---

## Several players

The provider tells the service of every player. Each has an id of its own, the source ID
with the player's address on the bus, such as `"mpris:1.42"`. The service chooses
which one shows with the same rule as for all sources (see
[Source rank](now_playing_architecture.md#source-rank)). All players have the same rank:
one takes over only when the one on show has been paused for a few seconds, or ends.
Clients see `"mpris"` for all of them.

- At the start, `ListNames` and `GetNameOwner` find the players that are open. Those that
  play are told first, so that one of them shows at once.
- `NameOwnerChanged` tells of each that opens or closes. A closed one is cleared.
- A player with two bus names counts once, and is closed when it has none left. `playerctld` is left out: it repeats what
  another player says.
- A player that doesn't answer within `PLAYER_ANSWERS_IN_S` doesn't hold up the others.

---

## Metadata Flow

Metadata refresh source:
- On each relevant `PropertiesChanged` or `Seeked` signal of a player
- When a player opens

Refresh operation:
1. Call `GetAll("org.mpris.MediaPlayer2.Player")`
2. Read `PlaybackStatus`, `Metadata` and `Position`. A player that leaves `Position` out
   has none
3. Normalize title/artist/album/track_id, and give the length and the position in seconds
4. Forward `TrackMetadata(source_id="mpris", ...)` via
   `now_playing.set_metadata("mpris:<address>", ...)`

Nothing asks for the position as the track goes on: `TrackMetadata.position_now()` counts
from the last one, and a pause or a jump brings the next.

Clear behavior:
- If status is `Stopped`, the provider clears that player, also if it still names its last
  track.

---

## Artwork Flow

Linux MPRIS artwork is resolver-driven, matching the SMTC model.

Current behavior:
- Provider does **not** show a cover itself.
- Provider forwards track metadata only (`title`, `artist`, `album`, `track_id`) via `set_metadata()`.
- `NowPlayingService` triggers `AlbumArtResolver` for `mpris` track changes.
- Resolver uses MusicBrainz + Cover Art Archive to populate artwork through
  `prepare_artwork()` and `publish_artwork()`.

Rationale:
- Consistent cross-platform behavior with Windows SMTC path.
- Avoids relying on player-specific `mpris:artUrl` quality/format/availability.
- Keeps all fallback and scoring logic centralized in the resolver pipeline.

---

## Dependency Decision

Library: `dbus-fast`

Pinned dependency in `pyproject.toml`:
- `dbus-fast>=5.0.22,<6.0.0; sys_platform == "linux"`

Selection rationale:
- asyncio-native API matching LedFx runtime model
- pure Python (no GLib mandatory runtime coupling)
- active upstream maintenance and recent releases

Alternatives considered but not chosen:
- `dbus-next` (stale cadence)
- `dbus-python` / `dasbus` / `pydbus` (loop/runtime mismatch or stale)
- `mpris2` helper package (stale)

---

## Validation Coverage

Unit tests:
- `tests/test_now_playing_mpris.py`

Covered behaviors:
- lifecycle no-op/reset behavior
- metadata forwarding and clear behavior
- the position, and several players, on a D-Bus of their own (`tests/test_now_playing_mpris_bus.py`)
- provider does not set artwork directly (resolver-driven artwork path)

Outstanding operational check:
- manual Linux smoke test with at least two real MPRIS players
  (for example Spotify + Firefox).

---

## Extension Points

Known future enhancements:
1. Preferred-player policy override (user-configurable tie-break)
2. Optional polling fallback for players with unreliable signal emission
3. Additional hardening policy for `file://` artwork path trust model

When changing provider behavior, keep this document aligned with:
- `ledfx/nowplaying/providers/mpris.py`
- `ledfx/core.py`
- `ledfx/nowplaying/service.py`
- `tests/test_now_playing_mpris.py`
