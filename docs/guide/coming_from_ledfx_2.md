# Coming from LedFx 2

LedFx 3.0.0 has a new web page, which replaces the old one. YeonV made the previous page and looked after
it for years, with bigredfrog and others. For most people, that page was LedFx, and the new one builds on
what they learned about how people use their lights. Thank you!

- **If you updated from LedFx 2**: your lights, scenes, presets and playlists are stored in LedFx, not in
  the page, so you'll find them on the new one. Only [a playlist that the browser kept](#what-the-new-page-doesnt-have)
  is missing. A bookmark to the old page takes you to the matching part of the new one, or to
  your lights.
- **If you're still on LedFx 2**: this guide describes a different page from yours. Yours is covered by
  the [LedFx 2.2.1 guide](https://docs.ledfx.app/en/v2.2.1/).

## You still see the old page after the update

LedFx 2 didn't tell browsers how long they may keep its page, so yours may show its saved copy for a few
days. Reload the page (**F5**, or pull down on a phone) and the new one appears.

## Your Blenders

For each light running the **Blender** effect, the old page made three extra lights without LEDs: `wall-mask`,
`wall-foreground` and `wall-background`, for example. The update moves their effects into
[the Blender itself](effects.md#mix-effects-with-the-blender), in your scenes and presets too, and removes
the three lights. It looks the same, except in these cases:

- With the main brightness below 100%, a Blender can be brighter than before, and mix its lights
  differently. LedFx 2 dimmed some of them twice.
- A scene that has the Blender but not its three lights always shows the effects those lights had when you
  updated. In LedFx 2, it showed whatever they had at that moment.
- If you gave such a light groups of LEDs, its picture can be a little sharper, or repeated differently.
- LedFx 2 never changed the size of the three. If you later gave the Blender's light more LEDs or a
  different number of rows, its effects were stretched. Now they're drawn at its size.
- If you chose a frequency range for the Blender's light, its three effects now follow that range.
- If one of the three was switched off, the Blender could stay dark. Now it shows that effect.

For the last three, the page lists the Blenders affected, under **What the update changed**.

Such a light is kept if something else needs it: for example, if it follows the song that's playing, or a
scene sets it without the Blender. It's also kept if you gave it its own frequency range, or shifted its
effect. A light that you made yourself is kept too, and so is one with a different icon or a name that
doesn't end in `-mask`, `-foreground` or `-background`. Any lights that are kept are now ordinary lights,
in the list and in Home Assistant, and the Blender keeps showing them.

**Don't need such a light any more?** Open it and press **Save as preset**. Then open the Blender, choose
the same effect for that part, and then the preset. Save your scenes and presets that use this Blender again, and remove the light.

## What the new page doesn't have

| On LedFx 2's page | Now |
|---|---|
| MIDI controllers and gamepads | Not in LedFx 3.0.0. [Keep your mappings](#keep-your-midi-and-gamepad-mappings) for a later version. Until then, [Play live](play_live.md) shows your scenes as big buttons on a phone or a tablet |
| The sound of another device's browser (web audio) | A [sound server, a cable or a microphone](where_is_your_music.md). An app that sends its own sound to LedFx still works |
| An address that a scene calls | LedFx keeps the address, but nothing calls it any more: the old page did that itself. [Home Assistant](home_assistant.md#do-something-else-when-a-scene-starts) can do something when a scene starts |
| The Spotify player | Spotify's own app. LedFx [follows the songs](song_moments.md) with Soloist, Spotify's speaker program |
| The BG Visualiser | Nothing like it. The [Frontend](../effects/matrix/frontend.md) effect, which showed its picture, is still available for other programs |
| Keybeat2d's frame picker | You [type the frame numbers](../howto/keybeat.md#put-its-frames-on-the-beat) |
| A playlist of scenes that the browser kept | [Playlists](../settings/playlists.md) in LedFx, which keep running without a browser. Make yours again there |
| Scene tags | LedFx keeps them, but the page doesn't show them |
| One page for several copies of LedFx | Open each one at its own address |
| LedFx Cloud | A [backup](../settings/general.md#backup) in a file. See [below](#did-you-use-ledfx-cloud) |
| The flow page, lyrics, finding LEDs with a camera, guest mode, the buttons of a Fire TV remote, keeping the screen on | Nothing like it |

Need one of these? Then stay on LedFx 2.2.1 for now, and
[tell us what you use it for](https://github.com/LedFx/LedFx/issues/2735). That helps us decide what comes
first.

## Keep your MIDI and gamepad mappings

They're stored in the browser where you made them, not in LedFx. Nothing in LedFx deletes them, but clearing the
browser's data does. So save them to a file:

1. Open LedFx in that browser, at the same address as before.
2. Open **Settings**. Under **Backup**, press **Save** beside **MIDI and gamepad mappings**. If it isn't
   there, this browser has none for this address.

LedFx 3.0.0 can't use the file yet. Keep it for a later version that supports controllers.

## Your browser is too old for the new page

The new page needs Chrome or Edge 111, Firefox 128, Safari 16.4, or newer.
On an iPhone or iPad, that means iOS 16.4 or iPadOS 16.4. An older browser shows a message that the page can't start.

- **Update the browser.** On an iPhone or iPad, that means updating iOS or iPadOS.
- **On a computer or an Android tablet that no longer gets updates**, try another browser. Some still
  release new versions for old systems.
- **Use another device.** Everything you set up is stored in LedFx, so every device shows the same thing.
- **For a tablet on the wall**, [Home Assistant](home_assistant.md) can start your scenes and switch your
  lights on and off, if its own page works on that tablet.

## Did you use LedFx Cloud?

LedFx Cloud was an experiment on the old page. It stored presets, playlists and configs on a server that the
LedFx project doesn't run, so we can't recover or delete anything there. A config contains the
passwords and keys for your devices and services, such as an MQTT broker. **If you uploaded one, change those
passwords and keys.**
