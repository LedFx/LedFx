# Govee

LedFx sends colors to Govee lights over your network. That works with lights that have **LAN Control** and
that take colors from games, which Govee calls Razer Chroma. Govee lists them under
[Supports Razer Chroma Connect](https://desktop.govee.com/razer/devices).

## Which ones work

People told us that these work, with **Stretch over the light** off:

- H6061 Glide Hexa Light Panels
- H6167 TV Backlight, for 40 to 50 inch
- H61BA RGBIC LED Strip Light, 16.4 ft
- H61D5 Neon Rope Light 2, 16.4 ft
- H615C RGB LED Strip Light, 50 ft

**Don't buy a Govee curtain or net for LedFx.** LedFx can't show a picture on them:

- **H70B1 Curtain Lights** take one color for each hanging string, 20 in all.
- **H6811 Net Lights** lit only a part of their LEDs.

Does yours work, or not? Tell us on [Discord](https://discord.gg/xyyHEquZKQ).

## Turn on LAN Control

1. Open the light in the Govee app, and press the gear at the top right.

   ![A light in the Govee app, with the gear at the top right](../_static/devices/govee/settings.jpg)

2. Check that the light is in your Wi-Fi, and switch **LAN Control** on.

   ![Wi-Fi settings and the switch LAN Control](../_static/devices/govee/LAN_switch.jpg)

   Is there no such switch? Govee [says](https://app-h5.govee.com/user-manual/wlan-guide): unplug the light, plug
   it in again, wait about 30 minutes and look again.
3. Look up how many segments the light has, under **Layout and Calibration**. Here it is 10.

   ![Panels with the numbers 1 to 10](../_static/devices/govee/segments.jpg)

## Add it to LedFx

Open **Devices** and press **Add a device**. LedFx [finds Govee lights](finding_devices.md) once LAN Control is on.
Type the number of segments beside yours, and press **Add**. If it isn't listed, choose **Govee** and type
its **Address**, which your router shows, and the **Number of segments**.

While LedFx uses the light, it sets its brightness to 100%. When LedFx stops, the light goes back to its own scene.

## When it doesn't work

- **The light is offline.** LedFx asks it for its status before it sends colors. The answer comes to UDP port 4002 of
  LedFx's computer, so a firewall has to let that through, and no other program there may use the port. If you
  can't change that, switch **Send without an answer** on, under **Advanced**. LedFx then can't tell whether the
  light is there.
- **The colors cover only a part of the light.** Check the number of segments. Then try **Stretch over the
  light**, under **Advanced**.
