# First steps

LedFx is a program on a computer in your home. You use it in a browser. On the
computer it runs on, the address is <http://localhost:8888>. From a phone or another
computer, put the IP address of that computer in place of `localhost`.

This guide is about the page that comes with LedFx 3.0.0. If yours looks different, see
[The page of LedFx 2](page_of_ledfx_2.md).

The **Lights** page starts with four steps, and ticks each one when it is done:

![The first steps on the Lights page](../_static/guide/first-steps.jpg)

1. **Connect your LEDs.** If LedFx found something on your network, one press adds it.
   Otherwise choose what you have: see [Add a light](add_a_light.md). Nothing to
   connect yet? **Try it on the screen** makes a light that is only there: see
   [Try LedFx without lights](../howto/dummy_matrix.md).
2. **Choose the sound.** That is a microphone, what the computer plays, or a sound
   server in your home. [Where is your music?](where_is_your_music.md) helps you choose.
3. **Choose an effect.** Press a light, then the picture of an effect. It starts at
   once. See [Effects and colors](effects.md).
4. **Keep it as a scene.** One press brings your lights back to how they are now. See
   [Scenes](../settings/scenes.md).

LedFx also asks there whether it may send its developers a report when something goes wrong in
it, and whether it may look for new versions by itself. It does neither until you say yes: see
[Privacy](../privacy.md#crash-reports).

## Where things are

| Page | What it is for |
|---|---|
| **Lights** | Everything that shines: switch it on, give it an effect, change how bright it is |
| **Scenes** | What several lights do together, playlists and color pads |
| **Audio** | What LedFx listens to, and what happens in silence |
| **Devices** | The hardware behind your lights |
| **Explore** | All that LedFx can do, and where to find it |
| **Settings** | LedFx itself, Home Assistant and other programs, backup |

A *device* is the hardware, such as a WLED. A *light* is what you give an effect to.
LedFx makes a light for each device, and you can make more:
[one light of several devices, or of a part of one](../howto/virtuals.md).

## Where to go next

| You want, or see | Go to |
|---|---|
| The lights lag or stutter | [What to check first](../troubleshoot/network.md#what-to-check-first) |
| Your lights and scenes in Home Assistant | [Home Assistant](home_assistant.md) |
| A lighting desk or QLC+ beside LedFx | [Lighting desk](../howto/soundswitch_dmx.md) |
| Windows blocks or removes LedFx | [What to do then](../installing.md#when-windows-blocks-or-removes-ledfx) |
