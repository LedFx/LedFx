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
| `recording.txt` | How fast each light was, how busy the computer was, and who watched the previews, for a person to read. Without a running LedFx, only that there is no recording |
| `recording.log` | The log of these seconds, with the lines of LedFx that `ledfx.log` leaves out |
| `frames.csv` | Each frame of these seconds, and each step of an effect. `nothing` is a draw that failed, or that had to wait while the light was being changed |

## The recording

A running LedFx records for five seconds before it makes the file (`ledfx/api/v2/recording.py`), whatever its settings say. Whoever asks meanwhile gets the same file. Nothing is measured before and after.

- **The log:** a handler of its own keeps every line of LedFx's, and those of libraries from INFO on. Neither `ledfx.log` nor the console gets more than else. What one place logs more than 200 times is left out, and `recording.txt` says how many lines that were.
- **The frames:** `Drawing.record()` tells of each draw when it was due, when it began, how long it took and how much of that its thread was computing. The rest is waiting: for another thread, a lock or the computer. Windows counts the computing in steps of 16 ms, so `frames.csv` leaves it out there, and only the average in `recording.txt` means something.
- **The computer:** `ledfx/support_package/computer.py`. Of the processor's name, only words are shown that processors are known to have.
- **The previews:** `PreviewSampler.record()` tells of each frame that was handed to who watches. Browser sources of OBS say in their `User-Agent` that they are.

`recording.txt` is made of `Said(…)` lines, which are cleaned as a line of the log is.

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
