# The support package

A zip file that people add to a report on GitHub: `GET /api/v2/system/support-package`, or `ledfx --support-package` for a LedFx that doesn't start. Everybody can read it there, and what was posted can't be taken back. So it is made from what may be in it, and what LedFx doesn't know is left out.

## What is in it

| File | What it has |
|---|---|
| `read-me.txt` | What was replaced and left out, and that people should look through it |
| `about.json` | The version, the system, how LedFx was installed, the sound |
| `lights.json` | The state of the lights, devices and connections, how fast the lights are drawn, and what is wrong. Only from a LedFx that runs |
| `settings.json` | The settings |
| `ledfx.log` | The log, made from `ledfx.log.json` |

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
