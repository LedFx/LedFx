# The support package

A zip file that people add to a report on GitHub: `GET /api/v2/system/support-package`, or `ledfx --support-package` for a LedFx that doesn't start. Everybody can read it there, and what was posted can't be taken back. So it is made from what may be in it, and what LedFx doesn't know is left out.

## What is in it

| File | What it has | Made in |
|---|---|---|
| `read-me.txt` | What was replaced and left out, and that people should look through it | `ledfx/support_package/__init__.py` |
| `about.json` | The version, the system, how LedFx was installed, the sound | the same, and `ledfx/api/v2/support_package.py` |
| `lights.json` | The state of the lights, devices, hubs and integrations. Only from a LedFx that runs | `ledfx/api/v2/support_package.py` |
| `settings.json` | The settings | `ledfx/support_package/settings.py` |
| `ledfx.log` | The log with its older files | `ledfx/support_package/log.py` |

## What stays in a text

A line of the log has a text of LedFx's own code with values in it: `Device %s: %s`. LedFx reads such texts from its compiled modules (`own_texts.py`), finds the one that a line was made from, and cleans only the values. In a value (`cleaning.py`), this stays:

- a sentence of at least three words that is in LedFx's code or a library's
- words of a short list, the names of settings, types and choices, and numbers of up to six digits
- the word for a name or an address

All else becomes `[...]`. If something useful is missing, make it a part of the logged text, and not a value: `_LOGGER.info("The sender of %s is closed", name)`. A text that is put together before it is logged can't be known again.

## Names

`private_values.py` collects the names, secrets and texts from `config.json`, its backups and the computer. A name and the id of the same thing get one word, such as `[Light 1]`. It is found in each way that a log writes it: with `\xfc` or `%C3%BC` for ü, in upper and lower case, as an id of LedFx 2. An address gets its word wherever it comes up.

At the end, `still_private` looks through the finished files for all of them once more. It should find nothing: if it does, it takes it out, and LedFx logs how often.

## Settings

`settings.py` shows a setting if its type says that it can't be private: a switch, a number, a choice, a color. A new text setting is left out by itself. **A number is shown.** If you add one that says something about a person, such as a place, mark it as `Secret()`, or add it to `_NOT_SHOWN`.

## Which lines of the log

LedFx 2 wrote passwords and keys into its log, in the same file. LedFx 3 writes the time with a point, `10:00:00.123`, where LedFx 2 has a comma (`FILE_LINE_START` in `ledfx/log_formatter.py`). Only lines with a point are taken. Don't change that format without a look here. The first development versions of 3.0.0 wrote a comma too, so their lines are left out as well.

## Tests

`tests/test_support_package.py` fills every setting there is with a private text, puts all of them into a log in each way to write them, and looks for them in the file. The settings come from the models, so a new one is tested without a change there.
