# The page of LedFx 2

LedFx 3.0.0 has a new web page, and it is the only one. YeonV made the page before it and looked after
it for years, with bigredfrog and others. For most people that page was LedFx, and the new one builds on
what they found out about how people use their lights. Thank you!

- **You updated from LedFx 2**: your lights, scenes, presets and playlists are in LedFx, not in the page,
  so you find them on the new one. Only [a playlist that the browser kept](#what-the-new-page-doesnt-have)
  isn't there. A bookmark of the old page leads to the part that has the same, or to
  your lights.
- **You have a release of LedFx 2**: this guide is about another page than yours. Yours has the
  [guide of LedFx 2.2.1](https://docs.ledfx.app/en/v2.2.1/).

## You still see the old page after the update

LedFx 2 didn't say how long a browser may keep its page, so yours may show it for some
days from what it kept. Reload the page (**F5**, or pull it down on a phone) and the new one is there.

## Your Blenders

For each light with the effect **Blender**, the old page made three more, without LEDs: `wall-mask`,
`wall-foreground` and `wall-background`, for example. The update puts their effects into
[the Blender itself](effects.md#mix-effects-with-the-blender), also in your scenes and presets, and removes
the three lights. The picture stays the same, but for these things:

- With the main brightness below 100%, a Blender can be brighter than before, and mix its lights in
  another way. LedFx 2 dimmed some of them twice.
- A scene that has the Blender but not its three lights always shows the effects that these had when you
  updated. In LedFx 2 it showed what they had just then.
- If you gave such a light groups of LEDs, its picture can be a little sharper, or repeated in another way.
- LedFx 2 never changed the size of the three. If you gave the Blender's light more LEDs or other rows
  later, its effects were stretched. Now they draw at its size.
- If you chose a frequency range for the Blender's light, its three effects follow that now.
- If one of the three was switched off, the Blender could stay dark. Now it shows that effect.

For the last three, the page says which Blenders it was, under **What the update changed**.

Such a light stays if something else needs it: when it follows the song that plays, or when a scene sets it
without the Blender, for example. It also stays if you gave it a frequency range of its own, or shifted its
effect. A light that you made yourself stays as well, and so does one with another icon or a name that
doesn't end in `-mask`, `-foreground` or `-background`. All that stay are lights like any other now,
in the list and in Home Assistant, and the Blender goes on showing them.

**You don't need such a light any more?** Open it and press **Save as preset**. Then open the Blender, choose
the same effect for that part, and the preset. Save your scenes and presets with this Blender again, and remove the light.

## What the new page doesn't have

| On the page of LedFx 2 | Now |
|---|---|
| MIDI controllers and gamepads | Not in LedFx 3.0.0. [Keep your mappings](#keep-your-midi-and-gamepad-mappings) for a later version. Until then, [Play live](play_live.md) has your scenes as big buttons, for a phone or a tablet |
| The sound of another device's browser (web audio) | A [sound server, a cable or a microphone](where_is_your_music.md) |
| An address that a scene calls | LedFx keeps the address, but nothing calls it any more: the old page did that itself. [Home Assistant](home_assistant.md#do-something-else-when-a-scene-starts) can do something when a scene starts |
| The Spotify player | Spotify's own app. LedFx [follows the songs](spotify.md) with Soloist, Spotify's speaker program |
| The BG Visualiser | Nothing like it. The effect [Frontend](../effects/matrix/frontend.md), which showed its picture, is there for other programs |
| The frame picker of Keybeat2d | You [type the numbers of the frames](../howto/keybeat.md#put-its-frames-on-the-beat) |
| A playlist of scenes that the browser kept | [Playlists](../settings/playlists.md) in LedFx, which go on without a browser. Make yours again there |
| The tags of scenes | LedFx keeps them, but the page doesn't show them |
| One page for several LedFx | Open each LedFx at its own address |
| LedFx Cloud | A [backup](../settings/general.md#backup) in a file. See [below](#did-you-use-ledfx-cloud) |
| The flow page, lyrics, finding LEDs with a camera, the guest mode, the buttons of a Fire TV remote, keeping the screen on | Nothing like it |

Do you need one of these? Then stay with LedFx 2.2.1 for now, and
[tell us what you do with it](https://github.com/LedFx/LedFx/issues/2735). That helps to decide what comes
first.

## Keep your MIDI and gamepad mappings

They are in the browser where you made them, not in LedFx. Nothing in LedFx deletes them, but clearing the
browser's data does. So save them to a file:

1. Open LedFx in that browser, at the same address as before.
2. Open **Settings**. Under **Backup**, press **Save** beside **MIDI and gamepad mappings**. If it isn't
   there, this browser has none for this address.

LedFx 3.0.0 can't use the file yet. Keep it for a version that has controllers.

## Your browser is too old for the new page

The new page needs Chrome or Edge 111, Firefox 128, Safari 16.4, or a newer version of them.
On an iPhone or iPad, that is iOS 16.4 or iPadOS 16.4. An older browser says that the page can't start.

- **Update the browser.** On an iPhone or iPad, that means iOS or iPadOS.
- **On a computer or an Android tablet that gets no updates**, try another browser. Some still have new
  versions for old systems.
- **Use another device.** Everything you set up is in LedFx, so each device shows the same.
- **For a tablet on the wall**, [Home Assistant](home_assistant.md) can start your scenes and switch your
  lights, if its own page works there.

## Did you use LedFx Cloud?

LedFx Cloud was an experiment on the old page. It kept presets, playlists and configs on a server that the
LedFx project doesn't run, so we can't get anything back from it or delete it there. A config has the
passwords and keys of your devices and services, such as an MQTT broker. **If you uploaded one, change those
passwords and keys.**
