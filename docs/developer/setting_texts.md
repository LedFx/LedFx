# Names and help of settings

The page shows a name and a help text for each setting. They come from `InForms(title=…, help=…)`
in `ledfx/configuration/fields.py`. API v1 shows the field's `description` instead. Don't change
that, nor the names in the code, the API and the stored files.

## Write plain English

This is for every text that people read: settings, messages, buttons and docs. Write the way a native
speaker would explain LedFx to a friend. Read each sentence aloud, on its own. If you stumble, change it.

- Say what is happening now with "-ing": "Nothing is playing", not "Nothing plays now".
- Use the usual word: "because", not "as"; "instead of", not "in place of"; "even" or "including",
  not "also"; "automatically", not "by itself".
- Avoid chains of "of": "the bridge's page", not "the page of the bridge".
- Say what something does, not that it "gets", "has" or "takes" something: a controller supports
  DDP, and a file contains the settings.
- Use contractions: don't, can't, it's. Speak to the reader as "you".
- Call each thing by one word: a **light** is what gets an effect, and a **device** is the hardware
  behind it. You **press** a button, **choose** from a list, and **switch** something on or off.
  **LedFx's settings** are what people change, and the **installer** is what installs LedFx on Windows.

## Rules for settings

- **One name for one meaning.** Before you make up a name, look in the table below, and at
  similar effects or devices. Two settings that do different things need two names.
- **The help says what you see when you change it.** Write it for someone who has never seen
  the effect. Which way is more? What happens at 0? When does it have no effect? Read the code
  first.
- **Write the help in full sentences,** each with a period.
- **Don't use words from the code,** such as filter, impulse, melbank, virtual or multiplier.
- **Always spell it "color".** A hook rejects the other spelling.
- **Put the unit in the name,** in brackets: (seconds), (ms), (Hz), (LEDs), (pixels).
- **A share is a percentage.** For a share of a whole, or a strength from nothing to full, set
  `percent_of` in its `InForms` to the value that means 100%, usually 1. The page then shows
  35%, not 0.35, so leave (%) out of the name, and write "at 50%" in the help, not "at 0.5".
  Speeds, times, counts and turns stay plain numbers, even from 0 to 1.
- **Reuse settings that several effects share.** They're in `ledfx/effects/settings.py`, with their
  name and help. Write only the `description` for API v1 again.

Ask for what LedFx connects to in the same order everywhere: **Name**, **Address**, **Port**,
then the user and password or the **Access token**, then the rest.

- **Address** accepts a host name or an IP address. The help says which device or program it belongs to.
- **Port**: the help says what listens there and what the usual number is. Put it under **Advanced**,
  unless there is no usual number.
- Also put under **Advanced** anything that someone with one ordinary controller never needs.
- For a device, the same settings are in the same order in every type: see `SETTINGS_IN_ORDER` in
  `ledfx/devices/__init__.py`. **Icon** comes right after **Name** there.

After a change, generate [the catalogue](translations.md#the-catalogue) and
[the API's schemas](developer.md#the-v2-openapi-spec) again, and look for the old name in `docs/`.
`tests/api_v2/test_schemas_routes.py` checks the rules that a machine can check.

## The words

| Word | What it means |
|---|---|
| **Bass**, **mids**, **highs** | The low, middle and high sounds. Not lows, low band or beat |
| **Color of …** | The color that one part has: of the bass, of the bar, of the peak marks |
| **Use the gradient** | The gradient sets the colors, instead of the ones chosen one by one |
| **Speed** | How fast the effect moves on its own |
| **Color speed** | How fast its colors move along the gradient |
| **Reactivity** | How much the sound changes the effect. With **Speed**, **Size**, **Density** or **Spin** before it: how much it changes that |
| **Response speed** | How quickly the effect follows a change in the sound |
| **Threshold** | How loud something has to be before it counts |
| **Rise of …** | How much louder a part of the sound has to get, whatever its loudness |
| **Smoothing** | Higher or on is calmer, with fewer quick jumps |
| **Fade speed** | How fast something goes out. Higher is faster |
| **Afterglow** | How long something stays bright. Higher is longer |
| **Fade time (seconds)** | The same, as a time |
| **Fall speed** | How fast a bar or mark falls back |
| **Bars** | Shapes that grow with the sound, and how many there are. Not bands: those are the parts that LedFx splits the sound into |
| **Bounce** | What reaches the end comes back. Off: it starts again at the beginning |
| **Turn around** | It starts at the other end |
| **Grow from the middle** | It grows to both sides, instead of from one end |
| **Detail** | Higher shows more and smaller shapes |
| **Blur** | How far neighboring LEDs blend into each other |
| **LED** | One of the small lights on a strip or a matrix |
| **Pixel** | A dot in a picture or on a screen, before it reaches the LEDs |
