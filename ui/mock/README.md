# Mockups: which light uses which LEDs

On this branch, the page of a device shows live what the whole device shows, and which of
its LEDs each light uses. That part works with a real LedFx. This folder only takes
pictures of it, with made-up lights.

It isn't meant to be merged as it is. It is parked here to be picked up later.

## Take the pictures again

It needs Linux, `uv sync` in the repository, and `npm ci` and `npx playwright install chromium`
in `ui/`. Then, in `ui/`:

```sh
npm run build
scripts/isolated.sh node mock/shoot.ts
```

It starts a LedFx of its own with the dummy devices in `config.json`, without a network and
without sound, and writes to `pictures/`. The page is told that the dummies are WLEDs with made-up
addresses. The colors are what LedFx would send to them.

## What is left

- **Zigzag matrix:** if only LedFx knows how the matrix is wired, the preview of the device
  shows every second row mirrored.
- **Matrix lights that aren't whole rows:** they are listed below the matrix, with every range of
  LEDs. For a light that has some columns, that is a long list that says little.
- **Very short lights:** 10 of 300 LEDs have no room for their number, on a phone and on a
  computer.
- **The device's own light:** while it is off and other lights use parts, this page neither shows
  it nor links to it. It is still on _Lights_ and in the list of devices.
- **Many lights:** six on one strip were tried, not more.
- **Load:** what one more live preview costs wasn't measured.
- **Tests:** there are none yet, also none for screen readers and the keyboard.
- **Texts:** they are only in `ui/messages/en.json`, and somebody should read them before they are
  translated. "3 lights" is put together without a plural form.
