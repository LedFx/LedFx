# Now-Playing

## Overview

The **Now Playing** feature connects LedFx to your music playback and drives three types of visual update automatically:

- **Gradient** — extracts a color palette from the album artwork and applies it to your selected virtual and active effects.
- **Track Text** — scrolls the artist, album, and track title across chosen virtuals when a new track starts.
- **Album Art** — displays the album artwork on chosen virtuals for a configurable duration.

All three are independent — you can enable any combination of them.

## Sources

Now Playing receives track information from **providers**. Three are currently built in:

| Provider | Platform | Setup required |
|---|---|---|
| **Sendspin** | Any | Yes — see [Sendspin](/settings/sendspin.md) |
| [**SMTC**](https://learn.microsoft.com/en-us/uwp/api/windows.media.control.globalsystemmediatransportcontrolssessionmanager?utm_source=chatgpt.com) | Windows only | Turn on Now Playing |
| [**MPRIS**](https://specifications.freedesktop.org/mpris-spec/latest/) | Linux only | Turn on Now Playing |

### The Now Playing switch

SMTC and MPRIS tell LedFx what the media players on this computer play. That is
off until you turn on **Now Playing** in the settings (`now_playing_enabled`, or
`local_players` of `/now-playing` in the v2 API), because the artist and title
are sent to MusicBrainz to find a cover, and the cover is stored in the assets.
Turning it off again clears the track and deletes the stored cover.

The switch covers these two only. A Sendspin server that you added sets the
current track and its cover also when the switch is off.

When Sendspin is the active audio source, it will be the active now-playing provider exclusively. Noting that any local audio on the host machine may be completely unrelated to the sendspin source.

Otherwise, SMTC or MPRIS will be the active now-playing provider, providing metadata for whatever the platform reports as the currently playing media (Spotify, browsers, media players, etc.) on the host machine.

LedFx requests album covers directly from Sendspin's artwork channel. If a
cover does not arrive, LedFx can also fetch the artwork URL in the metadata.

On Windows, LedFx shows the cover that the player supplies. A browser can supply the wide thumbnail of a video instead, which LedFx does not show. For that case, for a player without a cover, and on Linux, the track metadata is normalised to remove common cruft ( such as HD Official Video ) and submitted to [MusicBrainz](https://musicbrainz.org/) / [Cover Art Archive](https://coverartarchive.org/) to resolve the album artwork.

Simple scoring algorithms are used to attempt to select the most relevant album art, avoiding "best of" and various music music anthologies. It is a relatively weak implementation that we will improve over time.

The MusicBrainz / Cover Art Archive response will be several seconds after the initial display of the track title.

## Accessing Now Playing Settings

Navigate to **Settings** → **Features** and locate the **Now Playing** section.

![Now Playing in the Features panel](/_static/settings/now_playing/now_playing1.png)

Select **Manage** to open the Now Playing configuration dialog.

![Now Playing configuration dialog](/_static/settings/now_playing/now_playing2.png)

The dialog has a top section showing the current playing album art, track and album title. It is then divided into three sections: **Gradient**, **Track Text**, and **Album Art**.

---

## Gradient

When enabled, LedFx extracts a color palette from the current track's album artwork and applies it as a gradient to your selected virtuals with active effects.

![Gradient section](/_static/settings/now_playing/now_playing3.png)

| Setting | Description |
|---|---|
| **Enabled** | Toggle gradient updates on or off. |
| **Variant** | Controls how the gradient is tuned for LEDs. `led_safe` uses softer, desaturated colors; `led_punchy` is vivid and saturated; `led_max` pushes colors to full intensity. |
| **Virtuals** | Which virtuals to update. Leave empty to apply to all virtuals. This is a drop-down multi-picker, all available virtuals will be listed, and the user can toggle each on / off as part of the selected set|

The gradient is re-applied each time album artwork changes. If no artwork is available for a track, the gradient is left unchanged.

Effects with a gradient have a **Gradient Source** setting, saved per effect
on each virtual. `auto` (the default) follows the global settings above.
`manual` ignores album artwork. `album` follows the current artwork even
when global updates are off, and uses the saved manual gradient when no
artwork is available.

---

## Track Text

When enabled, a scrolling text effect showing the artist, album, and track title is temporarily applied to chosen virtuals at the start of each new track.

![Track Text section](/_static/settings/now_playing/now_playing4.png)

| Setting | Description |
|---|---|
| **Enabled** | Toggle track text on or off. |
| **Duration** | How long (in seconds) the text effect runs before restoring the previous effect. Set to `0` for permanent display. Maximum is 60 seconds. The text effect will restore the original effect once the single scroll pass has completed. |
| **Virtuals** | Which virtuals to show the text on. Track text is **only applied to virtuals listed here** — leaving this empty disables it entirely. This is a drop-down multi-picker, all available matrix virtuals will be listed, and the user can toggle each on / off as part of the selected set|
| **Preset** | Optionally base the text effect on an existing user `texter2d` presets (colors, font size, speed, etc.). Default will use the "reset" configuration. |

---

## Album Art

When enabled, the current album artwork is displayed on chosen virtuals for a configurable duration.

![Album Art section](/_static/settings/now_playing/now_playing5.png)

| Setting | Description |
|---|---|
| **Enabled** | Toggle album art display on or off. |
| **Duration** | How long (in seconds) the artwork effect runs before restoring the previous effect. Set to `0` for permanent display. Maximum is 60 seconds. |
| **Virtuals** | Which virtuals to show the artwork on. Leaving this empty disables album art entirely. This is a drop-down multi-picker, all available matrix virtuals will be listed, and the user can toggle each on / off as part of the selected set|

Album art uses the `imagespin` effect internally with the **artwork** preset. The artwork image is saved in the assets as now_playing image and referenced by the effect. It is overwritten with each new track, preventing unwanted image cruft.

---

![Example: gradient and track text applied on track change](/_static/settings/now_playing/now_playing6.png)
