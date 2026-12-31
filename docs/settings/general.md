# Settings and backup

## Backup

Under **Settings**, **Backup** puts everything you've made into one file: devices, lights,
scenes, presets and settings.

- **Export…** saves the file. Switch on **With passwords and keys** if the file is for another
  LedFx, or before you replace everything here, and keep that file to yourself.
  Without them, you may have to enter them again.
- **Choose a file…**, under **Import**, replaces everything with what's in such a file. LedFx keeps a
  copy of what you had, and restarts. If the file has no passwords or keys, the page tells you
  which ones to enter again.
- **Start over…** removes everything you've made, and resets the settings to those of a new LedFx.

The copies that LedFx keeps are in its folder: see
[When something doesn't work](../troubleshoot/trouble.md#copies-that-ledfx-makes).

To move to another computer, export on the old one and import on the new one. Your own
[pictures](asset_workflow.md) aren't in the file: copy the `assets` folder too. Other programs
that know your LedFx, such as Home Assistant, then treat the new computer as the same LedFx.

If both computers keep running LedFx, such a program treats the two as one. To give
one of them its own identity, stop LedFx there, remove the `instance_id` line from
[`config.json`](../troubleshoot/trouble.md#where-ledfx-keeps-its-files), and start it again. LedFx has no button for this.

## Settings

| Setting | What it does |
|---|---|
| **Scene at the start**, **Playlist at the start** | What LedFx starts with |
| **Look for WLEDs at the start** | LedFx adds each WLED it finds |
| **Look for devices** | LedFx looks for devices on your network, and lists them under **Add a device**. It doesn't add any automatically |
| **Crash reports**, **Check for updates** | What LedFx may send to the internet on its own. Both are off until you choose: see [Privacy](../privacy.md) |

Some of the settings under **Advanced**:

| Setting | What it does |
|---|---|
| **Listen on** | `0.0.0.0` lets other devices at home open the page. With `127.0.0.1`, only the computer that LedFx runs on can |
| **Port** | The port for LedFx and its page, usually 8888 |
| **One transition for all lights** | Changing one light's transition changes it for every other light too |
| **Dark when a light stops** | When a light stops, its LEDs go black. Otherwise they may keep the last picture. Either way, a WLED goes back to its own effect a few seconds later. It's on unless you switched it off: updating from an older LedFx to 3.0.0 switches it on once. While **Send to the lights** is off, this setting makes LedFx keep sending black, so switch it off if another program is to control the lights |

The page's language isn't one of these settings. LedFx is only in English for now. Once it has
been translated, **Language** lets you choose, separately for each browser.

Changes here take effect when you press **Save**. A setting marked **after a restart** takes effect
once you then press **Restart LedFx**.

What LedFx hears, and what your lights do when the sound stops, are under **Audio**: see
[Sound and silence](directing_audio.md).
