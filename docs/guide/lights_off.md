# Lights off

To make everything dark, press **Lights off** on the **Lights** page. All the lights that
LedFx is using go dark. Lights that LedFx doesn't use stay as they are.

The effects keep running in the meantime, as the previews show. **Lights on** brings
them back.

| You want | Use |
|---|---|
| One light off | The switch on its card. With **Dark when a light stops** on, it fades out, and fades back in when you switch it on again, over the **Transition time** in the light's settings, unless its **Transition** is **None** |
| Everything dark | **Lights off** |
| Dark when the music stops | **When the sound stops**, under **Audio**: see [what you can choose there](../settings/audio.md#when-the-sound-stops) |
| Another program to control the lights | First, under **Settings** and **Advanced**, switch off **Dark when a light stops**: while it's on, as it is unless you changed it, all lights stay dark, and LedFx keeps sending black. Then switch off **Send to the lights**. A WLED goes back to its own effect, and other lights keep their last picture |

Home Assistant can do the first two and the last one as well: see
[Home Assistant](home_assistant.md).
