# Govee

LedFx sends colors to Govee lights over your network. This works with lights that have **LAN Control** and
can take colors from games, a feature Govee calls Razer Chroma. Govee lists them under
[Supports Razer Chroma Connect](https://desktop.govee.com/razer/devices).

## Which ones work

People have told us that these work, with **Stretch over the light** switched off:

- H6061 Glide Hexa Light Panels
- H6167 TV Backlight, for 40 to 50 inch
- H61BA RGBIC LED Strip Light, 16.4 ft
- H61D5 Neon Rope Light 2, 16.4 ft
- H615C RGB LED Strip Light, 50 ft

**Don't buy a Govee curtain or net for LedFx.** LedFx can't show a picture on them:

- **H70B1 Curtain Lights** take one color for each hanging string, 20 in all.
- **H6811 Net Lights** only lit some of their LEDs.

Does yours work or not? Tell us on [Discord](https://discord.gg/xyyHEquZKQ).

## Turn on LAN Control

1. Open the light in the Govee app, and press the gear at the top right.

   ![A light in the Govee app, with the gear at the top right](../_static/devices/govee/settings.jpg)

2. Check that the light is on your Wi-Fi, and switch on **LAN Control**.

   ![Wi-Fi settings and the switch LAN Control](../_static/devices/govee/LAN_switch.jpg)

   No switch? Govee [says](https://app-h5.govee.com/user-manual/wlan-guide) to unplug the light, plug it
   back in, wait about 30 minutes and look again.
3. Under **Layout and Calibration**, look up how many segments the light has. This one has 10.

   ![Panels with the numbers 1 to 10](../_static/devices/govee/segments.jpg)

## Add it to LedFx

Open **Devices** and press **Add a device**. LedFx [finds Govee lights](finding_devices.md) once LAN Control is on.
Enter the number of segments next to your light, and press **Add**. If it isn't listed, choose **Govee** and enter
its **Address**, which your router shows, and the **Number of segments**.

While LedFx is using the light, it sets its brightness to 100%. When LedFx stops, the light goes back to its own scene.

## When it doesn't work

- **The light is offline.** LedFx asks the light for its status before it sends colors. The reply comes back to UDP
  port 4002 on the computer LedFx runs on, so the firewall has to let it through, and no other program there can use
  that port. If you can't change that, switch on **Send without waiting for a reply** under **Advanced**. LedFx then can't tell
  whether the light is reachable.
- **The colors only cover part of the light.** Check the number of segments, then try **Stretch over the
  light** under **Advanced**.
