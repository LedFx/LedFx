# A plan for LedFx's source folders

This is the plan for [#3870](https://github.com/LedFx/LedFx/issues/3870). It is agreed, and nothing has moved yet. The numbers are from main at `9f9d41515`, 1 January 2027. #4010 and #4020 came into main after that. Their files are added by hand: two for `ledfx/network/`, and `silence_feed.py` for `ledfx/audio/`.

## In short

Today 115 Python files lie directly in `ledfx/`, and what belongs together is hard to see. After this, 27 are left there, two of them new: what everything uses, and what starts LedFx. The others go into 13 new folders by topic: `audio`, `discovery`, `drawing`, `hubs`, `logs`, `network`, `pictures`, `presets`, `scenes`, `server`, `updates`, `virtuals` and `wled`. `utils.py`, `utilities/` and `libraries/` go away. Three of the four longest files are split.

**What stays as it is:** the API, `config.json` and everything that people see, but for the names of modules in the log. An effect, a device or an integration also stays where it is, because LedFx takes its type from the name of its file, and that type is in everybody's `config.json`.

**How:** a script moves the files of one topic and corrects everything that names them. So a pull request that got old isn't merged for weeks: run the script again on the newest main. The script also works backwards.

**Is it safe?** I tried all the moves at once, and threw the result away. Every module that could be imported before still could, both API documents stayed the same byte for byte, and the 9,178 tests that I ran passed. 582 Python files changed only in where they are and what they import. 13 more need a look by a person.

**When:** after 3.0.0. We copy many fixes from main to `release/3.0`, and about one in three of them would no longer fit by itself. Two small preparations can go in now.

**The order:** two preparations, 12 moves of one topic each, a test for the rule, then the splits.

## 1. The folders afterwards

### What belongs where

Rows are from the bottom to the top. **A file may import from its own row and from the rows below, never from one above.** Within a row, folders may use each other.

| Row | Folder or file | What belongs in it | What doesn't |
|---|---|---|---|
| 1 | files in `ledfx/`: `errors`, `events`, `messages`, `trouble`, `ids`, `names`, `color`, `consts`, `loop_thread`, `fsutil`, `power`, `notifications`, `signal_handlers`, `environment` (new) | What nearly every part uses, and what knows no other part | A helper that one folder uses: it goes into that folder |
| 1 | `network/` | Addresses, ports, names of hosts, downloads | Looking for devices: `discovery/` |
| 1 | `logs/` | Writing LedFx's log, and giving it to clients | The report file: `support_package/` |
| 1 | `translations/` | As today | |
| 2 | `configuration/` | The models of `config.json`, its store and its migrations | What changes the settings while LedFx runs |
| 2 | `drawing/` | When a frame is drawn, and the pictures of it for the page | What is in the frame |
| 2 | `pictures/` | Pictures: the user's, LedFx's own and those from the web. Checks, thumbnails, their colors | Album covers: `nowplaying/` |
| 2 | `presets/` | Presets, the colors and gradients, and what uses them | Effects that people build: `effect_builder/` |
| 2 | `licenses/`, `plugin_host.py`, `old_effect_types.py`, `registry.py` (new) | As today. `registry.py` is what effects, devices and integrations build on | |
| 3 | `audio/` | From the sound input to beats and loudness, with Sendspin and Snapcast | Effects, and `AudioReactiveEffect`, which they build on |
| 3 | `effects/`, `effect_builder/`, `nowplaying/` | As today. `effect_builder/` also gets the drafts and the saved effects | |
| 4 | `devices/` | One file for each type of device, and what these need to send | Code that uses the core. A test forbids it |
| 4 | `discovery/` | Finding devices and servers on the network and on this computer | Adding them |
| 4 | `hubs/` | Bridges and servers that devices are behind, and pairing with them | Talking to one: `devices/` |
| 4 | `wled/` | What LedFx does with a WLED apart from sending it pixels | The device type `devices/wled.py`, the integration, and the search |
| 5 | `virtuals/` | The lights: what each runs, which LEDs it has, and how it changes from one effect to another | Drawing in time: `drawing/` |
| 5 | `scenes/` | What changes several lights at once: scenes, playlists, color pads, song moments, silence | |
| 5 | `integrations/`, `actions.py` | As today | |
| 6 | `updates/` | Looking for a new LedFx, checking and installing it, and how this one was installed | |
| 6 | `support_package/`, `settings.py`, `left_out_secrets.py`, `derived_changes.py`, `crash_reports.py` | As today: they look at many parts | |
| 7 | `api/`, `server/` | The endpoints. `server/` is the HTTP server under them, its certificate and the web page | Work that a manager should do |
| 7 | `core.py`, `__main__.py`, `smoke_test.py`, `mac_tray.py` | Starting LedFx. They may use everything | |

Each new folder has an empty `__init__.py`. That matters: importing `ledfx.audio.flac` also runs `ledfx/audio/__init__.py`, so an import in there can make a circle.

### Which imports break this rule today

After all moves and splits, 7 imports that run at the start still go upwards. There are about 3,000 imports in `ledfx/`. The seven go into a list that may only get shorter:

| From | To | How it can go later |
|---|---|---|
| `audio/audio_input` | `api/websocket` | It sets one variable there. `audio/web_audio` can have it |
| `updates/tray_update` | `api/v2/core/jobs` and `api/v2/install_job` (two) | Jobs move out of the API |
| `configuration/models` | `audio/snapcast/config` | The settings of Snapcast move to `configuration/` |
| `audio/sendspin/discovery` | `discovery/mdns` | The file moves to `discovery/` |
| `discovery/artnet_discovery` | `integrations/dmx_input` | What both use of Art-Net gets a file of its own |
| `effect_builder/screen` | `devices` | `MatrixShape` moves to a lower row |

Imports inside functions are fewer: 7 go upwards today, and 2 after the splits (`configuration/models` to `virtuals/transitions`, and `support_package` to `api/v2/core/registry`). The same test lists them.

### Every file

A `+` marks a file that comes from somewhere else. `__init__.py` files aren't shown. Files without an ending are Python. `utils.py` and `utilities/security_utils.py` are missing here, as they are taken apart: see [the next part](#2-utilspy-and-utilities).

```text
ledfx/ (26)
    __init__ __main__ actions color consts core crash_reports derived_changes errors events
    fsutil git_version ids left_out_secrets loop_thread mac_tray messages names notifications
    old_effect_types plugin_host power settings signal_handlers smoke_test trouble
ledfx/api/ (69)
    assets assets_download assets_fixed assets_thumbnail audio_devices cache_images
    cache_images_refresh check_for_updates client_messages clients colors colors_delete
    com_ports config device devices effects find_devices find_launchpad find_lifx find_openrgb
    get_gif_frames get_nanoleaf_token info integration_dmx_input integration_dmx_input_pause
    integration_qlc integration_spotify integrations log migration_report migration_report_ack
    notification now_playing origin_policy ping playlists playlists_id power preset_delete
    presets scenes scenes_id schema schemas schemas_kind sendspin_discover sendspin_server
    sendspin_servers snapcast_server snapcast_servers utils v1_blender v1_compat venue
    venue_override venue_pause venues virtual virtual_dmx_pause virtual_effects
    virtual_effects_delete virtual_effects_fallback virtual_presets virtual_tools virtuals
    virtuals_tools websocket websocket_stop
ledfx/api/v2/ (5)
    install_job problem_recording recording resource_notices support_package
ledfx/api/v2/core/ (19)
    allowance app asyncapi backlog binding component_schemas encode form jobs live
    live_connection message openapi partial problem registry router stored turns
ledfx/api/v2/docs/ (5)
    SCALAR_LICENSE SCALAR_VERSION docs.html scalar.sha256 scalar.standalone.js
ledfx/api/v2/live/ (13)
    audio_level changes clients close diagnostics dmx log pictures previews signals song_part
    sound spectrum
ledfx/api/v2/models/ (43)
    audio config devices discovery dmx_input effect_drafts effect_node_types effect_nodes
    effects flashes found hubs ids images integrations jobs licenses live migration_report
    music_assistant names network_audio_servers now_playing pad_sets pairing palette
    playlist_player playlists plugins presets qlc removal scenes schema_texts schemas
    sendspin_servers snapcast_servers song_moments system translations trouble usage virtuals
ledfx/api/v2/routes/ (36)
    audio colors config devices discovery effect_drafts effects flashes found gradients hubs
    images integration_listeners integration_mappings integrations jobs licenses meta
    migration_report now_playing pad_sets pairing playlist_player playlists presets scenes
    schemas sendspin_servers snapcast_servers song_moments system translations virtual_effect
    virtual_tools virtuals websocket
ledfx/audio/ (17)
    +audio_devices +audio_inputs +audio_service +flac +network_audio_servers +pipewire_route
    +pipewire_watch +portaudio_retry +sendspin_servers +signals +silence_feed
    +snapcast_servers +song_parts +sound_watch +spectrum +stall_watch +web_audio
ledfx/audio/sendspin/ (6)
    +config +connection +discovery +identity +playback +stream
ledfx/audio/snapcast/ (3)
    +config +protocol +stream
ledfx/configuration/ (17)
    fields half_emoji hubs jsonshape +jsonutil labels lenient migration_report models
    +now_playing_references paths permitted_keys plugin presets randomize schema store
ledfx/configuration/migrations/ (24)
    beats_with_beatnn blender_parts dark_when_a_light_stops dmx_mapping_ids effect_type_names
    govee_segments hubs hyperhdr_limit leftover_blender_lights legacy new_ids
    new_ids_builtin_presets no_default_yes_to_updates opc_sync_mode palette qlc_effect_types
    real_strobe report sacn_universe_size song_moments v2 v3 v4 v5
ledfx/devices/ (35)
    adalight addresses artnet context ddp dummy e131 frame_sender govee hue +hue_bridge
    launchpad launchpad_lib lifx +lifx_library nanoleaf native_packet open_pixel_control openrgb
    +openrgb_client +openrgb_identity osc output_supervisor rpi_ws281x session_watch
    shared_universes spi_ws281x twinkly twinkly_client twinkly_squares udp universes wled
    wled_reports zengee
ledfx/devices/utils/ (1)
    rgbw_conversion
ledfx/discovery/ (17)
    +artnet_discovery +finders +finding +found +govee_discovery +hue_discovery
    +launchpad_discovery +lifx_discovery +mdns +mqtt_discovery +music_assistant_discovery
    +nanoleaf_discovery +openrgb_discovery +twinkly_discovery +udp_search +wled_discovery
    +zengge_discovery
ledfx/drawing/ (7)
    +beat +device_patterns +drawing +frame_times +keep_sending +preview +timed_condition
ledfx/effect_builder/ (24)
    beats cost description dials +drafts drawing effect follow formula frame letters listen
    made_up_sound node_types pace parameters pictures program recipes +saved_effects saved_type
    screen sources version
ledfx/effects/ (87)
    another_light audio bands bands_matrix bar blade_power_plus bleep blender block_reflections
    blocks chunchun clone color_chord concentric crawler demand digitalrain2d drop_build
    drop_pulse energy energy2 equalizer equalizer2d fade filter fire flame2d frontend
    game_of_life gifbase gifplayer glitch gradient hierarchy hsv_effect imagespin keybeat2d
    lava_lamp live_beat lows_clock magnitude marching math mel melbank melt melt_and_sparkle
    metro modulate multi_bar noise2d number parts pitch_spectrum pixels plasma2d plasmawled
    power radial rain rainbow random_flash real_strobe scan scan_and_flare scan_eye scan_multi
    scroll scroll_plus settings single_color smoke2d soap2d spectrum spotlight strobe template1d
    template2d temporal texter2d twinklefox twod vumeter waiting water waterfall2d wavelength
ledfx/effects/droplets/ (4)
    blob.npy laser.npy ripple.npy visualise
ledfx/effects/oneshots/ (1)
    oneshot
ledfx/effects/utils/ (10)
    blur few_leds frame_memory image_asset logsec_helper noise_plane overlay pose song_text
    words
ledfx/hubs/ (3)
    +behind_hubs +hubs +pairing
ledfx/integrations/ (7)
    dmx_input mqtt mqtt_hass music_assistant qlc spotify wled_audio_sync
ledfx/licenses/ (20)
    aubio-ledfx.txt beat-this-live.txt bzip2.txt font-8-bit-operator.txt font-press-start-2p.txt
    font-roboto.txt font-technique.txt libx11.txt libxcb.txt libxdmcp.txt
    microsoft-c-runtime.txt ncurses.txt nsis.txt portaudio.txt pyobjc.txt pyserial.txt
    python.txt scalar.txt velopack.txt zstandard.txt
ledfx/logs/ (5)
    +client_log +console_log +log_formatter +log_queue +log_records
ledfx/network/ (7)
    +connecting +listening +name_lookup +osc_connections +osc_messages +shared_udp_socket
    +udp_reading
ledfx/nowplaying/ (7)
    cover_downloads local_players models normalise same_song service sources
ledfx/nowplaying/album_art/ (3)
    base musicbrainz resolver
ledfx/nowplaying/providers/ (5)
    mpris music_assistant sendspin smtc soloist
ledfx/pictures/ (5)
    +assets +cache +gradient_extraction +image_utils +images
ledfx/presets/ (4)
    +palette +preset_manager +presets +usage
ledfx/scenes/ (6)
    +playlist_order +playlists +scenes +silence_scene +song_moments +venues
ledfx/server/ (3)
    +http_manager +https +web_page
ledfx/support_package/ (10)
    cleaning computer figures kept_draws log pause recording recording_text settings shipped
ledfx/translations/ (1)
    en.json
ledfx/translations/project.inlang/ (1)
    settings.json
ledfx/updates/ (9)
    +installation +self_update +setup_answers +signed_update +tray_update +update_list
    +update_source.json +updates +windows_app
ledfx/virtuals/ (5)
    +effect_transition +flashes +temporary_effects +transitions +virtuals
ledfx/wled/ (3)
    +wled_audio_reactive +wled_effects +wled_sound
```

The splits then add these files:

| Folder | New files |
|---|---|
| `ledfx/` | `environment`, `registry`; and `utils` for one more version, see [old import paths](#5-old-import-paths) |
| `audio/` | `audio_input`, `audio_analysis`; `melbank`, `live_beat` and `lows_clock` come from `effects/` |
| `configuration/` | `titles` |
| `devices/` | `device`, `device_manager` |
| `drawing/` | `pixel_ranges` |
| `effects/utils/` | `fonts`, `graphs` |
| `network/` | `downloads`, `own_addresses`, `urls` |
| `pictures/` | `open_pictures`, `picture_checks` |
| `virtuals/` | `virtual`; later `sharing` and `drafts_and_pads` |
| `wled/` | `wled_client` |

### Where I wasn't sure

| The plan | The other choice | Why I chose it |
|---|---|---|
| A file keeps its name: `discovery/wled_discovery.py`, `updates/updates.py` | Shorter names: `discovery/wled.py` | The same word still finds it in the log, in old issues and in the editor, and a move stays easy to check. We can shorten names later |
| `virtuals/` | `lights/`, as people call them | The code, the API and `config.json` say virtual |
| `hubs/` with 3 files | Into `devices/` | I tried that. `tests/test_device_core_boundary.py` refuses it, as they use the core |
| `wled/` with 3 files, later 4 | Spread over `audio/` and `devices/` | The issue asks for it, and `wled_audio_reactive` and `wled_effects` use each other |
| `server/` with 3 files | Leave them in `ledfx/` | It can't go into `api/`, where LedFx imports every file as an endpoint |
| `support_package/`, `licenses/`, `translations/` stay | Put them into the new folders | They are good today. `support_package/` also finds LedFx's files by where it lies |
| `crash_reports.py` stays | Into `logs/` or `support_package/` | It needs `updates/`, which is higher than `logs/`, and `core.py` loads it before most other parts |
| `now_playing_references.py` goes to `configuration/` | Into `nowplaying/` | That makes a circle: `nowplaying/__init__.py` imports the service, which needs the effects, which need the presets |

Names that a new folder can't have: those of a module of Python or of a library, such as `http`, `logging`, `platform` or `packaging`. Both app builds also look for modules inside `ledfx/`. None of the 13 names is taken.

## 2. `utils.py` and `utilities/`

| From `utils.py` | New home | Used by |
|---|---|---|
| `BaseRegistry`, `RegistryLoader`, `RegistryObject` | `registry.py` | effects, devices, integrations, both APIs |
| `WLED`, `WLEDNoAnswer`, `WLEDRefused`, `Form`, their limits, `wled_support_DDP`, `set_name_to_icon`, `get_icon_name`, and the `name_to_icon` that both use | `wled/wled_client.py` | devices, the WLED integration and search, virtuals |
| `get_local_ip`, `get_primary_ip`, `get_sorted_physical_ips`, `own_networks`, `is_this_computer`, `check_if_ip_is_broadcast`, `subnet_broadcast`, `clean_ip` | `network/own_addresses.py` | discovery, devices, integrations, core |
| `init_image_cache`, `get_image_cache`, `open_image`, `open_gif`, `image_from_url`, `download_into_cache`, `download_picture`, `DownloadedPicture`, `validate_local_image_path`, `builtin_src`, `on_black` | `pictures/open_pictures.py`, as one piece: they share the cache | pictures, now playing, effects, API v1 |
| `currently_frozen`, `runs_in_container`, `read_ledfx_dotenv`, `get_icon_path`, `log_packages` | `environment.py` | start, updates, licenses, crash reports |
| `generate_title`, `MadeTitle`, `plain_title`, `finite_number` | `configuration/titles.py`; `finite_number` to `configuration/fields.py` | the schemas |
| `GAP`, `START_AFTER_END`, `pixel_range_problem` | `drawing/pixel_ranges.py` | virtuals, test patterns, API |
| `Graph`, `Tag`, `Plot_range`, `Teleplot` | `effects/utils/graphs.py` | effects that are being debugged |
| `get_mono_font`, `get_font` | `effects/utils/fonts.py` | `keybeat2d` and `effects/utils/overlay` |
| `aggressive_top_end_bias`, `nonlinear_log` | `effects/math.py` | three effects |
| `pixels_boost` with its `log_256`, `resize_pixels`, `shape_to_fit_len` | `drawing/preview.py` | only that |
| `generate_default_config` | `configuration/presets.py` | that, presets and scenes |
| `clip_at_limit`, `extract_positive_integers` | `effects/keybeat2d.py` | only that |
| `extract_uint8_seq` | `devices/artnet.py` | only that |
| `AVAILABLE_FPS` | Goes with the stand-in | only devices from elsewhere |

| From `utilities/` and `libraries/` | New home |
|---|---|
| `gradient_extraction.py`, `image_utils.py`, `libraries/cache.py` | `pictures/`, whole |
| `security_utils.py`: `url_for_log`, `error_for_log`, `without_url_secrets`, `is_host`, `host_for_people`, `address_without_login` and the `ws_url_...` functions | `network/urls.py` |
| `security_utils.py`: `safe_urlopen`, `safe_urlopen_within`, `validate_url_safety`, `is_blocked_ip`, the lists of networks, `tls_context`, `build_browser_request`, `DownloadTooLarge`, `MAX_IMAGE_SIZE_BYTES` | `network/downloads.py`, as one piece: it keeps a download away from addresses that it must not reach |
| `security_utils.py`: the allowed kinds and sizes, `validate_pil_image`, `refuse_too_many_scans`, `validate_image_mime_type`, `resolve_safe_path_in_directory`, `validate_local_path` | `pictures/picture_checks.py` |
| `utilities/__init__.py` | Deleted: nobody imports from it |

Constants, error classes and small types that aren't listed go with the function that uses them.

`security_utils.py` gets a pull request of its own, with nothing else in it.

**What to watch:** `read_ledfx_dotenv` finds `ledfx.env` by where `utils.py` lies. `environment.py` lies in the same folder, so it goes on working there, and in no other.

## 3. The long files

I let a script count which fields the methods of each class share, and where they call each other.

### `virtuals.py`, 6,370 lines

Two classes: `Virtual` (2,247 lines), one light, and `VirtualManager` (3,467 lines), all of them.

- **First the file:** `Virtual` and the small functions that it needs go to `virtuals/virtual.py`, with about 2,500 lines. `VirtualManager` stays in `virtuals/virtuals.py`, with about 3,700. The manager imports `Virtual`, never the other way round. The small functions (`segment_problem`, `is_gap`) have to go with `Virtual`: left behind, they make a circle.
- **Then two jobs leave the manager:**
  - **Who gets the LEDs** when two lights share some: from `_making_way_for` to `_log_changes`, 28 methods, about 390 lines. Four fields are only used there. It becomes `virtuals/sharing.py`.
  - **Drafts and pads:** from `show_draft` to `why_pad_is_not_shown`, 13 methods, about 190 lines, with two fields of their own. It becomes `virtuals/drafts_and_pads.py`.

  Both become objects that the manager owns, as it owns `TemporaryEffects` today. They aren't parts of a class that is put together from several files: then everything would still share everything.
- **`Virtual` stays whole.** Its methods use its one lock in about 25 places, some of them through `_between_frames()`. Each group of its methods shares at least three fields with the others, and most share ten or more. Any cut would hand the lock across.
- **The rest of the manager stays together:** it changes what runs, stores it, and tells everybody, in that order.

### `effects/audio.py`, 3,622 lines

Three jobs: opening and closing the sound input, finding beats and loudness in it, and the base class of effects that hear it.

| Goes to | What | Lines |
|---|---|---|
| `audio/audio_input.py` | `AudioInputSource`, and loading PortAudio | about 2,000 |
| `audio/audio_analysis.py` | `AudioAnalysisSource`, the tempo methods, `SongSection`, `HeldNotes` | about 1,000 |
| stays | `AudioReactiveEffect`, `LateBlock`, `FrequencyRange` | about 330 |

- **Shared across the cut:** `AudioAnalysisSource` is built on `AudioInputSource`. It uses its settings, and `block_lock` is held while it works. Python doesn't care that they are in two files. Making two objects of them would change what the audio thread does, and isn't part of this.
- **The order at the top of the file counts.** `use_own_portaudio()` has to run before `sounddevice` is imported. That block goes to `audio_input.py` unchanged.
- `melbank.py`, `live_beat.py` and `lows_clock.py` go along to `audio/`. They aren't effects.
- `effects/audio.py` goes on offering the names that effects import from it.

### `devices/__init__.py`, 3,398 lines

- `devices/device.py`, about 1,900 lines: `Device`, `NetworkedDevice`, `AddressLookupDevice`, `SerialDevice` and what belongs to them.
- `devices/device_manager.py`, about 1,300 lines: `DeviceManager`.
- **Shared across the cut:** nothing but calls. `device_lock` stays in `Device`, and the manager has no lock.
- **`Device` stays whole:** `device_lock` is used in every part of it but one.
- `devices/__init__.py` goes on offering all its names. 45 modules, 82 files of tests and tools, and everybody who wrote a device of their own import from there.
- Later, as a change: the questions whether two devices may share an address (`is_universe_separated` and the like, about 290 lines) hold no state, and could become plain functions.

### `presets.py`, 3,435 lines

It stays. It is one table, LedFx's own presets, and no code. Splitting it makes nothing easier to find.

## 4. The order

### Now, before 3.0.0

Neither moves a file.

| | Pull request | Why now |
|---|---|---|
| A, #4036 | `test: keep new files out of ledfx/ itself`. A list of today's files there. Only `registry.py` and `environment.py` may still join it | Otherwise the folder goes on growing. `osc_connections.py` and `osc_messages.py` came in with #4010, and `silence_feed.py` with #4020. They are on the list, and move with 1 and 11 |
| B, #4037 | `refactor: find LedFx's own folder in one way`. `installation.py` and `web_page.py` ask for the folder of the package, not for their own. `check_update.py` takes `update_source.json` from where the installed app has it. The example of a logger in API v2's document becomes `ledfx.core`, and two descriptions in `configuration/models.py` no longer name a module. `ui/api/schemas.json` is made again | These are the places where a move would change what LedFx does or what its API says |

B changes one example in the document for API v2, and two descriptions in the schemas. Nothing else in the plan changes what the API says.

### After 3.0.0: the moves

Each is made by the script. "Touches" counts all files of the pull request, most of them only for an import.

| | Topic | Files that move | Touches | Risk | What to look at |
|---|---|---|---|---|---|
| 1 | `network`, with the script itself in `tools/` | 7 | 28, and those of #4010 | low | |
| 2 | `wled` | 3 | 16 | low | |
| 3 | `hubs`, and four helpers to `devices` | 7 | 40 | low | |
| 4 | `server` | 4 | 31 | medium | The web page is found. Two path filters in `ci.yml` |
| 5 | `updates` | 9 | 45 | **high** | See below |
| 6 | `logs` | 5 | 81 | low | Names in the log change |
| 7 | `discovery` | 17 | 84 | low | |
| 8 | `pictures` | 5 | 65 | low | |
| 9 | `presets`, drafts and saved effects | 7 | 69 | low | A path filter in `ci.yml` |
| 10 | `scenes` | 6 | 123 | low | After #3836, which renames `venues.py`. Path filters in `ci.yml` |
| 11 | `audio` | 28 | 142, and those of #4020 | medium | The smoke test names a module of Sendspin |
| 12 | `drawing` and `virtuals` | 12 | 176 | medium | After #3687, #3754, #3755 and #3868. Path filters in `ci.yml` |

**Why `updates` is the risky one.** A mistake there only shows when somebody updates:

- `.github/ci_scripts/sign_update.py` puts the folder `ledfx` on Python's path and imports `update_list` by its bare name. It has to be `ledfx/updates`.
- The release job checks out only `update_list.py` and `update_source.json`, by their paths. The job `try-signing` writes to `update_source.json` in two checkouts.
- `.github/scripts/check_update.py` changes `update_source.json` inside the **older** app, the one that gets the update. While that can be a 3.0, the file is in the old place. With only the new path, the test would first fail in the release pull request of 3.1. B makes it look in both.
- `installation.py` compares its own folder with that of the installed package. One folder deeper, it says "source" for everybody who used `pip` or `uv`, and they get the wrong advice on how to update. No error shows it. B mends this too.

So it isn't the first one. Before it goes in, two things have to work:

1. The job `update-windows`. A pull request doesn't run it, so start CI by hand.
2. An update on Windows from a published 3.0 to this build. CI can't do that now: while main has a development version, its "older" LedFx is the same code with a lower version.

### After the moves: the rule, then the splits

**C** is `test: say which folder may use which`, the rest of the test from [part 7](#7-what-keeps-it-tidy). It comes right after the 12 moves. Until 16 is in, it doesn't look at imports from and to `utils.py` and `utilities/`. Otherwise it would need a list of about 40 exceptions for a few weeks. One of the 7 exceptions has another name until 19: `effects/audio` imports `api/websocket`, and `audio/audio_input` takes that over in the split.

| | What | Risk | Proof beside the tests |
|---|---|---|---|
| 13 | `utils.py`: `registry`, `environment`, `own_addresses` | medium | The start of each app |
| 14 | `utils.py`: `wled_client` | low | |
| 15 | `utils.py`: `open_pictures` | medium | The tests for pictures and covers |
| 16 | `utils.py`: the rest. Only the stand-in is left | low | |
| 17 | `security_utils.py`, alone. `utilities/` goes | **high** | A second person reads it. The tests for blocked addresses |
| 18 | `devices/__init__.py` | medium | |
| 19 | `effects/audio.py` | **high** | Real sound on Windows, a Mac and Linux |
| 20 | `virtuals.py`, into two files | medium | |
| 21 | `virtuals/sharing.py` | **high** | This one changes code. Lights that share LEDs, on real devices |
| 22 | `virtuals/drafts_and_pads.py` | medium | This one changes code |

#3835 (areas) changes `virtuals.py`, `scenes.py` and the config. It is easiest between 20 and 21. If it starts sooner, 20 to 22 wait for it.

Each pull request also corrects "Key Structure" in `AGENTS.md` and the tables of the developer docs. The script does the paths. The tree in `AGENTS.md` is done by hand.

### How each is proved

1. **Same code.** A second script compares the syntax tree of every file before and after, with the imports written in the new way. What differs is listed, and a person reads only that. For all 12 topics together it was 13 files. For a split it compares each function and class instead.
2. **Same API.** The golden files of API v1 and both documents of API v2 don't change.
3. **Same types.** pyrefly finds no new error. Its list of old errors has paths, and the script corrects them.
4. **The finished apps start.** A pull request builds them only if it changes certain files, such as `ci.yml`. A change to `ci.yml` builds the others, but not the Mac app. So start the whole CI by hand for every move and every split: `gh workflow run ci.yml --ref BRANCH`. The smoke test then imports nearly every module in the Windows app, the Mac app and the Docker image.

**For a split, two more things:**

- **Tests that replace a name.** `monkeypatch.setattr("ledfx.effects.audio.sd", ...)` still works when `sd` is used in another file, but then it replaces nothing that matters. The test may go on passing and test nothing. So each split also changes these names in the tests. There are about 64 for `ledfx.utils`, 24 for `ledfx.effects.audio` and 16 for `security_utils`. A module that only hands on a name may not be named there.
- **The path filters in `ci.yml`.** They name `effects/` and `virtuals.py` today. `audio/` and the new files of `virtuals/` have to be in them, or the tests for Home Assistant stop running for that code.

### What collides with open work

I merged each open pull request into each of the 12 moves.

| Open | Collides with |
|---|---|
| #3687, lights follow the sound | `drawing`, and one page of the docs with `audio`. It already conflicts with main today |
| #3754, frame layers | `drawing`. **git merges it without a word, and then LedFx can't start:** the new file `frame_layers.py` still imports `ledfx.virtuals` in the old way |
| #3755, the short way | `scenes`, in one test. It already conflicts with main today |
| #3868, color order for DDP | `drawing`, in one line of `devices/udp.py` |
| #4010, OSC | It is in main now. It had one or two files each with `logs`, `audio`, `scenes`, `presets`, `network` and `drawing` |
| #3836, pad sets | An issue, no branch yet. It renames `venues.py`, so it goes before `scenes` |
| #3835, areas | An issue, no branch yet. See above |

**So `updates`, `discovery`, `hubs`, `wled`, `pictures` and `server` collide with none of them.**

There is a way out for the others. Merge main as it was before the move into the open branch, run the script on that branch, then merge the move. I did that with #3868 and #4010 and all 12 topics at once. Neither had a conflict, and the changes of both had exactly as many lines as before.

### What happens to fixes for `release/3.0`

I took the newest 40 fixes that touch LedFx's code and really went from main to `release/3.0`. For each I made the commit that main would have had after the moves, and let git copy it.

| | Fits by itself |
|---|---|
| As it is today | 33 of 40 |
| After all 12 moves on main | 22 of 40 |
| After the moves, if the script first moves the fix back | The 11 that no longer fit do so again |

- **git does follow a file that has moved.** All 22 gave the same files as the real copy.
- **It stops at the imports.** A fix that adds an import beside one that has changed is a conflict. Most of the 11 are that.
- **It asks about new files.** #3963 added `console_log.py`. git wants to know whether it goes to `ledfx/logs/` or to `ledfx/`.
- **The dangerous case is no conflict at all.** With one topic alone, #3797, #3796 and #3876 each fitted after some of the moves, but imported a module that `release/3.0` doesn't have. Only pyrefly or the tests notice that.
- Three of them I also did with a real `git cherry-pick`. #3955 fitted. #3963 and #3796 stopped, and fitted without a difference after the script had moved them back.

`copy.yml` can't run the script: it has a token that can write, and must run nothing but git. So after the moves, somebody copies such a fix by hand, with one command more. That is fine for the few fixes of a 3.0.x, and too much for now: 95 commits went there in the last five days.

**What could go in before 3.0.0:** A and B. Of the moves, `network`, `wled` and `hubs` would have stopped none of the 40 fixes. They could go in, but they help nobody before the release, so they wait too. The other nine must wait: each alone would have stopped or broken at least one, `drawing` six, `scenes` five and `logs` four.

**The splits wait longer.** git follows a file, not a part of one. After a split, a fix to the part that left is copied by hand in any case. So they start when 3.0.x has become quiet.

## 5. Old import paths

| Who | What they import | What happens |
|---|---|---|
| People who put an effect or a device of their own into LedFx's folders | Mostly `ledfx.effects`, `ledfx.effects.audio`, `ledfx.effects.temporal`, `ledfx.devices`, `ledfx.configuration`, `ledfx.color`, `ledfx.events` | These paths stay |
| The same | `ledfx.utils`: the WLED client, `BaseRegistry`, pictures, `Teleplot`, `AVAILABLE_FPS` | **A stand-in, for 3.1 only** |
| The docs | `from ledfx.utils import Teleplot`, and about a hundred paths | Corrected with each move |
| The integration and the app for Home Assistant | Nothing. They use the API, and start LedFx as a program | Nothing |
| `config.json` | The types of effects, devices and integrations: the last part of the module's name | Nothing, as those files keep their names |

The stand-in is a `utils.py` that gets the old names from their new homes and logs one warning that says where each is now. Nothing of LedFx's own may use it, and a test sees to that. It goes in 3.2. It is for using the old names, not for replacing them: who sets `ledfx.utils.something` to a function of their own no longer changes LedFx. The other moved modules get none, also not `ledfx.effects.melbank`, `live_beat` and `lows_clock`: I know of nobody who uses them, and an effect that can't be imported doesn't stop LedFx. It starts without it, and the log says which module is missing.

**Three things that show the new names:**

- **The log.** A line says `ledfx.logs.log_queue` and not `ledfx.log_queue`. Whoever filters by such a name has to change it. The last word stays the same. It belongs in the release notes.
- **The report file.** It leaves out lines of modules that it doesn't know. Right after the update to 3.1, `ledfx.log.json` still has lines of 3.0, and a moved module's old name isn't known any more: `ledfx.log_records` isn't, `ledfx.scenes` still is. `support_package/shipped.py` gets a list of the old names, in pull request 1, and loses it in 3.2.
- **Sentry.** A crash report has the module of each place in it, and Sentry groups by that. Expect a known crash in a moved file to come back as a new issue after 3.1.

## 6. How the moves are made

A script of about 250 lines, only with what Python brings. It goes into `tools/` with pull request 1, and is deleted after 3.0.x has ended.

1. It reads one list: each file, its new place, its topic.
2. It moves the files with `git mv`.
3. It corrects Python by its syntax tree. **Searching for the text isn't enough:** in most of LedFx's code `ledfx` is also the name of the running core. `ledfx.virtuals.get(...)` is the manager, and `import ledfx.virtuals` the module.
4. It corrects names in quotes, as the tests use them to replace something (about 300 places in `tests/`), and paths such as `ledfx/virtuals.py` in docs, workflows and comments.
5. ruff sorts the imports and formats, with the rules of today.
6. It prints what it can't know: a path that is built in pieces, a path in another checkout, a file that looks at its own place, a pattern. These corrections are in a list too, and the script stops if one of them no longer fits. What B mends leaves that list.

**To renew a branch:** start again from main and run it. All 12 topics take about 10 seconds. Nothing is merged.

**Backwards:** `BACK=1` turns the list round. All 12 topics there and back give main again, but for line breaks in 8 files.

### Why not a ready tool

I let each move `audio_devices.py`, which about 35 files import.

| Tool | What it did | Verdict |
|---|---|---|
| rope | 8 seconds. Imports were right. It left 26 lines with the old name, as it doesn't look into strings. **It also moved code:** in `effects/audio.py` the block that has to run before `sounddevice` is imported went below the other imports | No |
| libcst, `RenameCommand` | Right for imports. It left the strings. 5 minutes for the whole repository, for one name | No: about 100 names, and the strings are still to do |
| ruff | Doesn't move anything. Sorts imports well, and can forbid a path (`TID251`) | For step 5 only |
| `sed` | Mixes up the core and the package | No |

LedFx gets no new dependency.

## 7. What keeps it tidy

**`tests/test_folder_boundary.py`** comes with pull request A, on the base that the other boundary tests share. C adds the table of rows from part 1 to it. Then it checks:

- an import at the start goes to the same row or a lower one. The 7 exceptions are a list that may only get shorter, and so are the 2 inside functions. An import under `TYPE_CHECKING` is free: it doesn't run
- a new file isn't put directly into `ledfx/`. It does this from the start
- a new folder's `__init__.py` has no code
- nothing in LedFx imports the stand-in, which itself may import from every row

**The other boundary tests stay.** They say who may change something, which no import shows. Their lists go on naming files:

| Test | Today | Afterwards |
|---|---|---|
| `test_effect_boundary` | Owner: `ledfx/virtuals.py` | Owners: `ledfx/virtuals/virtuals.py`, and `virtual.py` after the split. **Not the folder:** `transitions.py` and `flashes.py` may not start effects |
| `test_config_boundary` | 19 owners, by file | The same managers, at their new paths. Not by folder either: then `scenes/playlist_order.py` could write the config too. `ledfx/utils.py` leaves the list of exceptions, and `ledfx/registry.py` takes its place |
| `test_plugin_host_boundary` | Names the classes in `effects/` that aren't effects | The two audio sources and `Melbanks` are gone from there |
| `test_device_core_boundary` | `DeviceManager` in `devices/__init__.py` | The same, in `devices/device_manager.py` |

**The path filters in `ci.yml`** decide which tests a pull request gets. A wrong one doesn't fail: the tests for Home Assistant just don't run. `tests/test_release_workflows.py` already checks some of these paths. It gets two more checks: each path in a filter exists, and the files that count today still count under their new names. From move 9 on, the filters name the folders `presets/`, `scenes/`, `virtuals/` and `audio/` and not their files, so that a split can't fall out of them.

## 8. What was decided

These were the questions of this plan. They were answered on 1 January 2027.

1. **When do the moves start?** After 3.0.0. Only A and B go in before it.
2. **Does `ledfx/utils.py` stay as a stand-in for effects and devices that people wrote themselves?** Yes, in 3.1 only, with a warning in the log.
3. **Which folders?** The 13 of this plan, with their names.

## What was tried, and what wasn't

**Tried,** with all 12 moves together unless it says otherwise:

- Every module can be imported, also after each topic alone. Two can't be, and couldn't before: one needs a Mac, the other a library that LedFx doesn't install.
- 9,178 tests: the boundary tests, API v1's golden files, the config, the API documents, devices, audio, virtuals, scenes, updates, licenses, the report file and the workflows.
- pyrefly, ruff and actionlint without a finding.
- A wheel has `update_source.json` and the new folders.
- An app built with PyInstaller on Linux, from the Mac's `.spec`, a day's work earlier than the final list (two files moved later). It started, and its smoke test found no module missing. The test then stopped at the web page, as I had put an empty one in its place.
- No circle among the imports: after each topic alone, after all, and after the splits. The last is computed from the code. No split was made.

**Not tried:**

- The Windows app, the Mac app, the Docker image and a real update. CI does the first three when it is started by hand.
- The whole test suite. CI does.
- Real lights and real sound.
- What Sentry makes of the new names.
- The splits themselves.
