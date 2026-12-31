# Add a light

Open **Devices** and press **Add a device**. LedFx makes a light for each device you
add.

## It was found

**Found on your network** lists what LedFx can see but you haven't added yet.

- **Add** adds it as it is, and **Add … devices** adds all of them.
- **Set up** is for a Hue bridge or a Nanoleaf: LedFx tells you which button to press on it.
- **Choose** is for a server, such as OpenRGB. Its page then lists the devices behind it, as
  a bridge's page does, and you add the ones you want.
- For a Govee or an Art-Net light, type its number of segments or LEDs before you press
  **Add**, because these lights don't tell LedFx.
- **Ignore** hides what isn't yours. You can still find it under **Show … ignored**.

Is yours missing? It has to be switched on, and on the same network as LedFx. Press **Search**.
[Finding devices](../devices/finding_devices.md) explains what LedFx can find, and what can get in
the way.

## By hand

1. Under **Choose a type**, press what you have.
2. Type a **Name**, and its IP address under **Address**. The light's app or your router shows the
   address. Set your router to always give the light the same address.
3. Press **Add**. The new light opens, and you can choose an effect.

LedFx asks many devices how many LEDs they have. For the others, type the **Number of
LEDs**: if the number is too low, the last ones stay dark.

## Which type is mine?

| You have | Choose |
|---|---|
| A strip or matrix with WLED | **WLED**. LedFx reads the number of LEDs and the size of a matrix from it. If it runs a version older than WLED 0.13, set **How LedFx sends to WLED**, under **Advanced**, to UDP |
| Philips Hue | **Philips Hue**, through its bridge: see [Philips Hue](../devices/hue.md) |
| Keyboard, fans or RAM with lights | **OpenRGB**, through its server: see [OpenRGB](../devices/openrgb.md) |
| LIFX, Nanoleaf, Govee, Twinkly, Twinkly Squares | The type with that name: see [Devices](../devices/index_devices.rst) |
| A bulb or controller that uses the MagicHome app | **Zengge / MagicHome** |
| A strip on the pins of a Raspberry Pi | **Raspberry Pi SPI (WS281x)**: see [its page](../devices/spi_ws281x.md) |
| A strip on an Arduino, over USB | **Adalight** |
| ESPixelStick | **DDP**: the only setting it needs is [choosing DDP as its input](https://github.com/forkineye/ESPixelStick/wiki/Supported-Inputs-and-Outputs#ddp) |
| Stage lights, or another LED controller | **DDP** if it supports it, otherwise **Art-Net** or **E1.31 (sACN)**: see [DDP](../devices/ddp.md), [Art-Net](../devices/artnet.md) and [E1.31 (sACN)](../devices/sacn.md) |
| No lights yet | **Dummy**: you see the effects on the screen only |

## Make your own strip

No LEDs yet? You can build a strip yourself, with a small controller that runs
[WLED](https://kno.wled.ge/):

![LedFx on a computer sends over Wi-Fi to a WLED controller, which has an LED strip](../_static/topology.png)

| You need | For a first strip |
|---|---|
| An LED strip where each LED can have its own color | WS2812B, 5 volts, 1 meter with 60 LEDs |
| A controller | A board with an ESP32. WLED's makers [advise against an ESP8266](https://kno.wled.ge/basics/getting-started/) for new builds |
| A power supply for both | 5 volts, 4 amps |
| Something to connect the wires | Soldering iron and solder |

1. With the power supply unplugged, connect it to the strip and to the controller, and the
   controller to the strip. [WLED's guide](https://kno.wled.ge/basics/getting-started/) and its
   [wiring pictures](https://kno.wled.ge/basics/wiring-guides/) show how. Power the
   strip from the power supply. Powering it through the board only works for a few LEDs that draw
   [less than 1 amp](https://kno.wled.ge/features/settings/).
2. [Install WLED](https://kno.wled.ge/basics/install-binary/) on the controller, and connect it to
   your Wi-Fi.
3. In WLED, open **Config**, then **LED & Hardware**, which older versions call **LED Preferences**.
   - Set the LED type, the pin that the strip's data wire is connected to, and the number of LEDs.
     LedFx reads the number from WLED: if it's too low, the last LEDs stay dark.
   - Leave **Enable automatic brightness limiter** on, and set **Maximum PSU Current** to no more than
     your power supply can deliver: 4 amps is 4000 mA. WLED starts at 850 mA, which keeps the strip dim.
4. Open WLED's own page on the computer that LedFx runs on. If you can switch the strip on there,
   LedFx can use it too.

### A longer strip

WLED allows 55 mA for each WS2812B at full white. So 60 LEDs draw 3.3 amps, and 5 meters with 300
LEDs draw 16.5 amps. That much current heats thin wires and can start a fire, so a longer strip
needs more than a bigger power supply:

- Wires that are thick enough, and fuses. [WLED's calculator](https://wled-calculator.github.io/) tells
  you which.
- From about 150 LEDs on, power fed in at more than one point along the strip.
- **Maximum PSU Current** in WLED, as above. WLED then dims the strip rather than draw more.

Read [WLED's tips for wiring](https://kno.wled.ge/advanced/wiring/) before you buy the parts. On
[Discord](https://discord.gg/xyyHEquZKQ), others can help you with it.

## It doesn't light up

- **Devices** shows whether LedFx can reach the device. If it's offline, it says why.
- Choose an effect that needs no sound, such as **Rainbow**. If that works, check the
  [sound](../settings/directing_audio.md) next.
- Two lights that use the same LEDs can't both be on at once. The card of the one that's off
  shows which one took over.
- The colors are there, but they stutter: see
  [Lights that stutter or lag](../troubleshoot/network.md).
