# Names and help of settings

People read the name and the help of a setting on the page, in LedFx's own words
(`InForms(title=…, help=…)` in `ledfx/configuration/fields.py`). API v1 shows the field's
`description` instead: that stays as it is, and so do the names in the code, the API and the
stored files.

## Rules

- **One name for one meaning.** Look in the table below, and at the effects or devices
  beside yours, before you make up a name. Two settings that do different things have two
  names.
- **The help says what you see when you change it,** to somebody who has never seen the
  effect. Which way is more? What happens at 0? When does it change nothing? Read the
  code first.
- **A help is one sentence or more,** each with its full stop.
- **No words of the code:** no filter, impulse, melbank, virtual or multiplier.
- **"Color"** has one spelling everywhere, and a hook refuses the other one.
- **The unit is in the name,** in brackets: (seconds), (ms), (Hz), (LEDs), (pixels).
- **A share is a percentage.** What is a share of a whole, or a strength from nothing to full,
  has `percent_of` in its `InForms`: the value that is 100%, mostly 1. The page then shows
  35%, not 0.35, so the name has no (%), and the help says "at 50%", not "at 0.5". Speeds,
  times, counts and turns stay plain numbers, also from 0 to 1.
- What several effects have is in `ledfx/effects/settings.py`, with its name and help. Use it
  from there. Only its `description` for API v1 is written again.

What LedFx connects to is asked in the same way everywhere: **Name**, **Address**, **Port**,
then the user and password or the **Access token**, then the rest.

- **Address** takes a host name or an IP address, and the help says of what.
- **Port** says who listens there and what the usual number is. It is under **Advanced**, unless
  there is no usual one.
- Under **Advanced** is also what somebody with one ordinary controller never touches.

After a change, make [the catalogue](translations.md#the-catalogue) and
[the API's schemas](developer.md#the-v2-openapi-spec) again, and look for the old name in `docs/`.
`tests/api_v2/test_schemas_routes.py` holds what a machine can check of these rules.

## The words

| Word | What it means |
|---|---|
| **Bass**, **mids**, **highs** | The low, middle and high sounds. Not lows, low band or beat |
| **Color of …** | The color that one part has: of the bass, of the bar, of the peak marks |
| **Use the gradient** | The gradient gives the colors, in place of those set one by one |
| **Speed** | How fast the effect moves by itself |
| **Color speed** | How fast its colors move along the gradient |
| **Reactivity** | How much the sound changes the effect. With **Speed**, **Size**, **Density** or **Spin** before it: how much it changes that |
| **Response speed** | How quickly the effect follows a change of the sound |
| **Threshold** | How loud something has to be before it counts |
| **Rise of …** | How much louder a part of the sound has to get, whatever its loudness |
| **Smoothing** | Higher or on is calmer, with fewer quick jumps |
| **Fade speed** | How fast something goes out. Higher is faster |
| **Afterglow** | How long something stays bright. Higher is longer |
| **Fade time (seconds)** | The same as a time |
| **Fall speed** | How fast a bar or mark comes down again |
| **Bars** | Shapes that grow with the sound, and how many there are. Not bands: those are the parts that LedFx splits the sound into |
| **Bounce** | What gets to the end comes back. Off: it starts again at the beginning |
| **Turn around** | It starts at the other end |
| **Grow from the middle** | To both sides, in place of from one end |
| **Detail** | Higher shows more and smaller shapes |
| **Blur** | How far LEDs beside each other run into one another |
| **LED** | One of the small lights of a strip or a matrix |
| **Pixel** | A dot of a picture or a screen, before it gets to the LEDs |
