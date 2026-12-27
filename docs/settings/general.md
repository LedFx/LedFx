# Settings and backup

## Backup

Under **Settings**, **Backup** has everything you made in one file: devices, lights,
scenes, presets and settings.

- **Export…** saves the file. Switch on **With passwords and keys** if another LedFx will
  get it, or before you replace everything here, and keep such a file to yourself.
  Without them, you may have to enter them again.
- **Choose a file…**, under **Import**, replaces everything with such a file. LedFx keeps a
  copy of what you had, and restarts. If the file has no passwords or keys, the page says
  which ones to enter again.
- **Start over…** removes everything you made, and brings the settings back to those of a new LedFx.

The copies that LedFx keeps are in its folder: see
[When something doesn't work](../troubleshoot/trouble.md#copies-that-ledfx-makes).

To move to another computer, export on the old one and import on the new one. Your own
[pictures](asset_workflow.md) aren't in the file: copy the folder `assets` too. Other programs
that know your LedFx, such as Home Assistant, then take the new computer for the same LedFx.

Do both computers keep running LedFx? Then such a program takes the two for one. To give
one of them an identity of its own, stop LedFx there, take the line `instance_id` out of
[`config.json`](../troubleshoot/trouble.md#where-ledfx-keeps-its-files), and start it again. LedFx has no button for this.

## Settings

| Setting | What it does |
|---|---|
| **Scene at the start**, **Playlist at the start** | What LedFx starts with |
| **Look for WLEDs at the start** | LedFx adds each WLED it finds |
| **Look for devices** | LedFx looks for devices on your network, and lists them under **Add a device**. It adds none by itself |
| **Crash reports**, **Check for updates** | What LedFx may send to the internet by itself. Both are off until you choose: see [Privacy](../privacy.md) |

Some of those under **Advanced**:

| Setting | What it does |
|---|---|
| **Listen on** | `0.0.0.0` lets other devices at home open the page. With `127.0.0.1` only the computer that LedFx runs on can |
| **Port** | Where LedFx and its page are reached, usually 8888 |
| **One transition for all lights** | A change to one light's transition changes that of every other light too |
| **Dark when a light stops** | The LEDs of a light that stops go black. Otherwise they can keep the last picture. A WLED goes back to its own effect a few seconds later either way. It is on, unless you switched it off: the update from an older LedFx to 3.0.0 switches it on once. While **Send to the lights** is off, LedFx goes on sending black with it, so switch it off if another program is to have the lights |

The language of the page isn't among these. LedFx speaks English only for now. Once it has
been translated, **Language** lets you choose, for each browser by itself.

What you change here counts once you press **Save**. A setting that says **after a restart** counts
once you then press **Restart LedFx**.

What LedFx hears, and what your lights do when the sound stops, is under **Audio**: see
[Sound and silence](directing_audio.md).
