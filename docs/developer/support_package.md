# The support package

A zip file that people add to a report on GitHub: `GET /api/v2/system/support-package`, or `ledfx --support-package` for a LedFx that doesn't start. Everybody can read it there, and what was posted can't be taken back. So it is made from what may be in it, and what LedFx doesn't know is left out.

## What is in it

| File | What it has |
|---|---|
| `read-me.txt` | What was replaced and left out, and that people should look through it |
| `about.json` | The version, the system, how LedFx was installed, the sound |
| `lights.json` | The state of the lights, devices and connections, and what is wrong. Only from a LedFx that runs |
| `settings.json` | The settings |
| `ledfx.log` | The log, made from `ledfx.log.json` |
| `recording.txt` | How fast each light was, when it was worst, how busy the computer was, and who watched the previews, for a person to read. Without a running LedFx, only that there is no recording |
| `recording.json` | The same in numbers, and what the text has no room for, for a program to read: [its fields](#the-fields-of-recordingjson) |
| `recording.log` | The log of that time, with the lines of LedFx that `ledfx.log` leaves out |
| `frames.csv` | The last frames, and those of the worst seconds of each light, with the steps of the effects. `nothing` is a draw that failed, or that had to wait while the light was being changed |

## The recording

Somebody starts it, makes the problem happen, and stops it (`/api/v2/system/problem-recording`, `ledfx/api/v2/problem_recording.py`). It ends by itself after ten minutes. Without one, LedFx records for ten seconds before it makes the file. `Recorder` in `ledfx/api/v2/recording.py` does both, whatever the settings say. Nothing is measured before and after.

- **The log:** a handler of its own keeps every line of LedFx's, and those of libraries from INFO on. Neither `ledfx.log` nor the console gets more than else. What one place logs more than 200 times in 10 seconds is left out. Of more than 3 MB the oldest lines go. `recording.txt` says how many lines that were.
- **The frames:** `Drawing.record()` tells of each draw when it was due, when it began, how long it took and how much of that its thread was computing. The rest is waiting: for another thread, a lock or the computer. Windows counts the computing in steps of 16 ms, and most draws begin just after one: a light that drew for 1.0 ms each time had computed for 0. So nothing is said of it there.
- **What stays of ten minutes:** `KeptDraws` (`ledfx/support_package/kept_draws.py`) has 24 bytes for each second of each light, and the 20,000 newest draws. Of the older ones, those of each light's worst seconds stay.
- **A light counts only while it's on.** LedFx looks once a second which ones are. So one that is switched off or deleted doesn't look slow.
- **When it was worst:** the ten longest times that a light stood still, with the time of day, and what was going on then. Lights that stood still together are one of these. `recording.json` has all of them.
- **The computer:** `ledfx/support_package/computer.py`. Of the processor's name, only words are shown that processors are known to have.
- **The previews:** `PreviewSampler.record()` tells of each frame that was handed to who watches. Browser sources of OBS say in their `User-Agent` that they are.

`figures_of()` in `ledfx/support_package/figures.py` computes what there is to say, once. `recording.json` has these figures, and `recording.txt` is written from them (`ledfx/support_package/recording_text.py`), as `Said(…)` lines, which are cleaned as a line of the log is. If that fails, the package has the log and the rest without them.

### The fields of recording.json

The unit is in the name: `_s` are seconds, and for a moment those since the recording began; `_ms` are milliseconds; `_percent` of a processor, or of the computer. `null` is what isn't known, and never 0. **If a field goes or means something else, give `FORMAT` the next number.** A new field needs none.

| Field | What it is |
|---|---|
| `format` | 1 |
| `why_none` | A sentence if there is no recording, and then there are no other fields. Else `null` |
| `started_at`, `duration_s` | When it began, in local time as in the other files, and how long it is |
| `computer` | `processors`; `all_programs_percent`: how busy all programs kept the computer; `ledfx_processors`: how many of them LedFx used, 1.0 is all the time of one; `threads_percent`: what each kind of LedFx's threads used of one, with the drawing threads that ended meanwhile |
| `watched` | `pages` and `obs_sources` that watched a preview; `listeners_of_v1`: those of the old API; `mb_a_second` for all previews |
| `log_lines`, `frames` | How many were `kept` in `recording.log` and `frames.csv`, and how many `left_out` |
| `stretches` | Every 5 seconds: `began_s`, `ended_s`, `all_programs_percent`, `ledfx_processors`, and how many pages and programs were `watching` |
| `happened` | What can make a light stand still: `at_s` and `what`, without names. The newest 2,000 |
| `moments` | When lights stood still, the worst first: `began_s`, the `light` and its `gap_ms`; `longest_draw_ms` and `latest_ms` in that second; how many `other_lights` stood still too; `all_programs_percent`, `ledfx_processors` and `watching` then; `just_before`: what happened from 2 seconds before, and how often |
| `lights` | One for each light that was on, first those with too few frames: see below |
| `previews` | The largest first: `source`, `kind`, `rows`, `columns`, `fps`, `wanted_fps`, `watchers` (`null` for the old API), `is_of_v1` |

Of a light, only the time counts that it was on:

| Field | What it is |
|---|---|
| `light`, `leds`, `effect` | The word for it, such as `[Light 1]`, as in every file; its size; its effect at the end |
| `fps`, `wanted_fps`, `frames` | Frames a second, how many there should be, and all of them |
| `on_s`, `came_on_s`, `went_off_s`, `was_deleted` | How long it was on, when it came on first, and when it went off if it stayed off |
| `sends_frames` | If not, its frames went to no device |
| `drew_nothing` | How often its effect failed, or had to wait as the light was being changed |
| `took_ms_average`, `took_ms_longest` | How long a frame took |
| `computing_ms_average`, `waiting_ms_average` | How much of that was computing. `null` on Windows |
| `effect_ms_average` | How much of it was the effect |
| `late_ms_average`, `late_ms_longest` | How long after it was due a frame began |
| `longest_gap_ms` | The longest time from one frame to the next |
| `one_processor_percent` | How busy it kept one processor, with the steps of its effect. `null` on Windows |
| `seconds` | Its seconds, in lists that are all as long: `second`, `frames`, `longest_gap_ms`, `longest_draw_ms`, `latest_ms`. A second without a frame isn't in them, but the last one can be. `null` for the steadiest lights if all lights together have more than 60,000 |

## The log

A line of `ledfx.log` is one text: nobody can tell LedFx's words from the name of a light any more. So LedFx writes each line a second time, into `ledfx.log.json` beside it, with its parts apart (`ledfx/log_records.py`): the text as it stands in the code, each value, and of an error its type, its number, where it came from and what caused it. It has 2 MB at most, and is as private as `ledfx.log`.

The support package shows the text, and cleans the values (`ledfx/support_package/log.py`). **So a text must never be put together before it is logged.** `tests/test_log_texts.py` checks every module for that:

``` python
_LOGGER.warning("Device %s: %s", name, error)  # yes
_LOGGER.warning(f"Device {name}: {error}")  # no: the name would be shown to everybody
```

- Log an error itself, and not `str(error)`: then its type, place and cause are shown. Its own text is not, as it can quote anything.
- A sentence with values that is itself a value: `Said("cannot send: %s", error)`.
- Where a thread is: `Stack(frame)`. The module, line and function of each call are shown, if the module is LedFx's, Python's or a library's. `ledfx.log` has the lines of the code too, with their folders.
- A name that comes from outside, such as a song's, or that of a light which was found and isn't in the settings: `Named(title)`. It is never shown, also if it is a word that LedFx has, such as "Rainbow".
- The version of a program: `VersionText(package.version)`. Without it, a version is left out, as "7.5.2016" can also be the name of a light.
- An error with a `Message` (`told`, or `message`) is shown with that sentence.

Of a library's line, only the module, the level and the type of an error are stored and shown. Of an effect or a device that somebody added to LedFx's folders, only the type of an error, if it is Python's or LedFx's (`ledfx/support_package/shipped.py`).

## What stays of a value

`ledfx/support_package/cleaning.py` decides:

- a number below a million, and an address that every computer has, such as `127.0.0.1`
- the names of LedFx's settings and types, and what one can choose there
- for a name, an id or an address in the settings, a word such as `[Light 1]`, the same one in every file

All else becomes `[...]`.

## Settings

`ledfx/support_package/settings.py` shows a setting if its schema says that it can't be private: a switch, a number, a choice, a color. Colors and gradients that people made themselves are shown too, without their names. A new text setting is left out by itself. **A number is shown.** If you add one that says something about a person, such as a place, mark it as `Secret()`.

## The last check

At the end, LedFx looks for every text of the settings, and for the names of the computer and its user, in all that is shown but the names of LedFx's own facts, and colors. It should find nothing. If it does, the line is left out, and `read-me.txt` says how many were.

## Tests

`tests/test_support_package.py` fills every setting there is with a private text, logs all of them in each way there is, and looks for them in the file. The settings come from the models, so a new one is tested without a change there.
