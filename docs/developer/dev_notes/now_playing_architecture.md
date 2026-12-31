# Now playing: sources, covers and the lights

`NowPlayingService` (`ledfx/nowplaying/service.py`, `now_playing` on the core) holds the track
that plays and its cover. Sources tell it what plays. It chooses the one that shows, tells the
clients, and changes the lights.

This page is for changing that, or [adding a source](#adding-a-source). What clients see is in
[API v2](../../api_v2.md), and in the [Now Playing API](../../apis/now_playing.md) of v1. What
people see is in [Now playing](../../settings/now_playing.md).

The service and the core name no source. What they have to know of one, it says of itself in a
`Source` (`ledfx/nowplaying/sources.py`).

## The sources

Each is a module in `ledfx/nowplaying/providers/`.

| Source | Who runs it | Its covers | It is cleared when |
|---|---|---|---|
| `sendspin` | The Sendspin stream (`ledfx/sendspin/stream.py`), so only while LedFx listens to that server | From the server | the server no longer says what plays, or the connection or the stream ends |
| `spotify` (`soloist.py`) | The Spotify integration | LedFx searches | nothing plays, another speaker of the account takes over, or the connection to Soloist ends |
| `music_assistant` | The Music Assistant integration | From the server | no speaker that it may follow plays or is paused, or the connection ends |
| `mpris` | The core, on Linux | LedFx searches | the player stops or closes |
| `smtc` | The core, on Windows | From the player, or else LedFx searches | Windows has no media session with music any more |

The core starts and stops the last two with the switch "Players on LedFx's computer"
(`now_playing_enabled`, `local_players` in v2): see `LedFxCore.reconcile_now_playing_runtime`.
Switching it off also clears their tracks, and deletes their covers and those that LedFx searched
for (`NowPlayingService.purge`). It is a privacy switch, so nothing of theirs may stay on the disk.

What the code of each can't say at one glance:

- **Sendspin** calls its provider on the stream's own thread, which also times the sound. So the
  provider only hands over to the core's loop. A streamed cover doesn't say which track it is
  for, and can come before that track: `_StreamArt` and `_EarlyHint` keep track of that. The
  address in the track's metadata gets its turn when no streamed cover came first, or when the
  server's was no use.
- **Soloist** also tells what the account plays on other speakers. That doesn't count.
- **Music Assistant** has many speakers. The provider follows one until it stops, or is paused
  while another one plays.
- **SMTC** reads only the session that Windows calls the current one, as listing all of them hangs
  on LedFx's loop. A game launcher can be that one, so a session needs an artist or a length. A
  read of the cover or the position can hang too. It runs on a thread of its own with a time limit,
  and the track is told before the cover is read. The wide thumbnail of a video is no cover.
  The Apple Music app sends "Artist — Album" as the artist: LedFx parts them, unless a name leaves a
  doubt.

### Players on Linux

`mpris.py` follows every player on the session D-Bus that has a name starting with
`org.mpris.MediaPlayer2.`. The desktop's bus says when one opens or closes, and a player says when
a property changes or somebody seeks. Then LedFx reads all properties of that player anew. The
library is `dbus-fast`, as it works on asyncio's loop. `dbus-python` and `pydbus` want one of GLib.

- Each player is a source of its own, such as `mpris:1.42`: the source's name and the player's
  address on the bus. A player with two names has one address, and counts once.
- `playerctld` is left out, as it repeats what another player says.
- A player that stopped is cleared, also if it still names its last track.
- One that hangs holds up the others for `PLAYER_ANSWERS_IN_S` at most.
- The cover that a player names (`mpris:artUrl`) isn't used. LedFx searches for one.

## Source rank

Several sources can play at once. The `rank` in `Source` decides which one shows:

- One with a higher rank takes over from the active one. One with the same rank doesn't.
- A paused track never takes over. When the active one has been paused for
  `PAUSE_COUNTS_AFTER_S`, any that plays takes over. A shorter pause is a track that loads. When
  the paused one plays again, its rank counts again.
- A source that names no track, such as a Sendspin server that is connected and silent, never
  takes over, unless its cover comes first, and gives way to any that names one.
- When the active one ends, the one that plays and has the highest rank shows at once. With only
  paused ones left, nothing shows for `PAUSE_COUNTS_AFTER_S`, and then one of them: some players
  say between two songs that they are stopped.

A source needn't know whether it shows. It goes on telling its track and bringing covers, and the
service keeps the last of each until its turn comes. `state_of(source_id)` is what a source has,
`get_current()` what shows.

A source with several players, as `mpris`, gives each an id with a colon. They share the rank.
Clients see only the part before the colon.

## From a track to the clients

`set_metadata()` compares `TrackMetadata.track_identity()` with the track that shows. For another
track it sends, in this order, `now_playing_metadata_changed`, `now_playing_track_changed` and
`song_detected`, and then has the cover looked up if the source brings none. When the cover is
there, `now_playing_artwork_changed` and a second `song_detected` follow, and before them
`now_playing_gradient_changed` if the cover has other colors. [The
events](../../apis/now_playing.md#events) are v1's. v2 has one notice, `now_playing`.

Nothing asks a player where its track is as it goes on. `position_now()` counts from the moment
the `TrackMetadata` was made, so make it as soon as the position is read. Clients count on by
themselves too, and hear of a position only when they would be wrong: after a pause, a resume or a
seek. `_counts_wrong()` decides that for v2. `_timing_diverged()` does for v1, whose clients go by
the clock on the wall.

The cover of the last song stays until the new one is there, or until LedFx knows that there is
none, so that the lights don't change twice.

## Covers

One file is on show: `now_playing/now_playing.<type>` in the user's assets. A new cover is prepared
in a private file beside it, and a rename puts it in its place:

1. `prepare_artwork()` checks and writes the private file, and extracts the
   [gradients](../gradient_extraction.md). It blocks, so never call it on the loop.
   `prepare_off_the_loop()` (`ledfx/nowplaying/album_art/resolver.py`) runs it in a thread, and
   cleans up when it is cancelled.
2. `publish_artwork()`, on the loop, shows the cover. If its source is waiting, the private file
   waits too.

A prepared cover has to be published or discarded, or its file stays until the next start.

A cover from an address that a source names goes through `download_picture()` (`ledfx/utils.py`),
which checks the address, the size and the picture. An address in the user's network is refused
unless the caller allows it: Sendspin does, and Music Assistant does for its own server alone.

### The search for a cover

For a source without covers, `AlbumArtResolver` asks `MusicBrainzArtProvider`
(`ledfx/nowplaying/album_art/musicbrainz.py`). That needs no account, but tells MusicBrainz artist,
title and album. So LedFx only searches while the switch "Players on LedFx's computer" is on, also
for Spotify. It doesn't search for a podcast or an advert (`TrackMetadata.is_song`). Soloist says what
is one, and so does Spotify's app on Linux, in `mpris:trackid`. Windows and the other players don't.

1. The names are cleaned (`ledfx/nowplaying/normalise.py`) of what YouTube adds to them, such as
   "- Topic" or "(Official Video)". What can belong to the name, as in "Roxy Music", only goes when
   the title begins with the artist without it: "Zara Larsson - Lush Life" on "Zara Larsson Music".
   When the title doesn't say, the search asks for both names, and the shorter one counts if none
   of the recordings found is by the longer one.
2. LedFx searches MusicBrainz for recordings, from strict to loose: with the album, without it,
   with the title as loose words, and with artist and title as plain text. The search ends at the
   first good cover: that of the song itself, on a release of the artist's own that is no
   compilation, live version or remix. Only without one do the looser searches run, and then the
   best of the others counts.
3. Every release of these recordings gets a score. It starts with MusicBrainz's own. The same or a
   similar title and artist count for it, also those of the release. A single comes before an album,
   and an album before an EP. A live version, remix or karaoke, a video, a compilation or
   soundtrack, and another artist's release count against it. The points are in `_ScoringRules`.
4. LedFx asks the Cover Art Archive for the front cover of the best release, then of the next,
   until one has a cover. It takes the small version: a full one can be larger than 10 MB, the most
   that `download_picture()` takes.

The number of results, of releases tried and the time limits are constants at the top of
`musicbrainz.py`. LedFx remembers only the last track, so a song that comes back is searched for
again.

MusicBrainz allows one request a second, and LedFx keeps to it, whatever song or player asks. It
also answers "currently busy" (503) to more than half of the requests at times, however slowly they
come. LedFx then asks up to four times more, with longer and longer pauses, and gives up on this
song. The provider raises `SearchFailed` for that, as for a missing connection, so that the
resolver doesn't remember the song as one without a cover: it is searched for again when the player
is paused, plays on or jumps to another place, but not at each report of the position. The next
track ends the search, also one that brings its own cover.

Another place to search is an `AlbumArtProvider` (`album_art/base.py`), listed where
`NowPlayingService` creates its resolver.

## What it does to the lights

| Part of `config.now_playing` | How | No virtuals listed means |
|---|---|---|
| `gradient` | `VirtualManager.apply_global_config()` gives it to the effects that run, and saves it. An effect whose `gradient_source` isn't `auto` is left alone | all |
| `track_text` | `VirtualManager.set_effect()` with `texter2d`: artist, album and title, cleaned as for the search | none |
| `album_art` | the same, with `imagespin` | none |

- Switching the gradient on, or adding virtuals to it, colors them at once if a cover shows. Track text
  and cover wait for the next one.
- Track text and cover start with `store=False`: a restart brings back the virtual's own effect. They
  need an open audio stream.
- `{title}`, `{artist}` and `{album}` in the text of a Texter are no part of these settings: the effect
  asks `NowPlayingService.with_song()` in each frame, through `EffectHost`. A paused song counts, and one
  that ended stays for `PAUSE_COUNTS_AFTER_S`, so that nothing flickers before the next one.
- As an empty list means all virtuals for the gradient, deleting its only virtual switches it off
  (`ledfx/now_playing_references.py`).
- All of it runs in `events.automated()`. Without that, a new song would count as something that a
  person did, and end the [silence](../silence_scene.md).
- In safe mode, none of it happens.

## Adding a source

A new source needs no change in `service.py` or `core.py`.

1. Add a module to `ledfx/nowplaying/providers/`, and import it in the `__init__.py` there. In it,
   say what LedFx has to know of the source:

   ```python
   SOURCE_ID = "radio"
   add_source(Source(SOURCE_ID, rank=3, brings_covers=True))
   ```

   `Source` in `ledfx/nowplaying/sources.py` explains each part.
2. On the event loop, call `ledfx.now_playing.set_metadata(SOURCE_ID, TrackMetadata(...))` with
   each change of the track, the position or the state, and `ledfx.now_playing.clear(SOURCE_ID)`
   when nothing plays any more or the connection ends. If LedFx can control the player,
   `TrackMetadata.controls` has what the player can do now, and v2 offers that.
3. For its covers there are three ways:
   - Without `brings_covers`, LedFx [searches](#the-search-for-a-cover). Then leave
     `artwork_url` empty: with one, LedFx neither searches nor downloads, and the last song's cover
     stays.
   - With the bytes in hand, prepare the cover with `prepare_off_the_loop()`. If that returns one,
     show it with `now_playing.publish_artwork()`.
   - With an address, `CoverDownloads.get()` in `ledfx/nowplaying/cover_downloads.py` gets the
     bytes on a thread, with a function of yours that calls `download_picture()` with
     `log_level=logging.DEBUG` and lets its `LedFxError` through. It makes one download at a time,
     warns once of an address that fails, and leaves that alone for a while. Call `worked()` or
     `failed()` once you know whether the cover was any use.

   If a track of a source with `brings_covers` has none, call `clear_artwork(SOURCE_ID)`. Only one
   with `is_switched` may call `request_album_art_lookup(SOURCE_ID)` instead, to have LedFx search
   after all: that doesn't look at the switch.
4. Something has to start and stop it:
   - A source that people set up is part of an integration, as `ledfx/integrations/spotify.py`.
     `stay_connected()` in `ledfx/connecting.py` connects again each time the connection ends.
   - One that asks the system of LedFx's computer has `is_switched=True`, and a class with
     `start()` and `stop()` in `local_players()`. For a system that has none yet, add it to
     `PLATFORMS` in `ledfx/nowplaying/local_players.py`, or clients hide the switch.
5. Add its name to the list in `tests/test_now_playing_sources.py`, to the description of `source` in
   `ledfx/api/v2/models/now_playing.py`, and to [Now playing](../../settings/now_playing.md) and the
   [Now Playing API](../../apis/now_playing.md). If it sends anything to somebody, it belongs in
   [Privacy](../../privacy.md) too.
