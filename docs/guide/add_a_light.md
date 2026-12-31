# Add a light

Open **Devices** and press **Add a device**. LedFx makes a light for each device you
add.

## It was found

**Found on your network** lists what LedFx sees and doesn't have yet.

- **Add** takes it as it is, and **Add … devices** takes all of them.
- **Set up** is for a Hue bridge or a Nanoleaf: LedFx tells you which button to press on it.
- **Choose** is for a server, such as OpenRGB. Its page then lists the devices behind it, as
  that of a bridge does, and you add those you want.
- For a Govee or an Art-Net light, type its number of segments or LEDs before you press
  **Add**. They don't tell LedFx.
- **Ignore** hides what isn't yours. It is still there under **Show … ignored**.

Is yours missing? It has to be on, and on the same network as LedFx. Press **Search**.
[Finding devices](../devices/finding_devices.md) says what LedFx can find, and what can be in
the way.

## By hand

1. Under **Choose a type**, press what you have.
2. Type a **Name**, and its IP address under **Address**. The app of the light or your router shows the
   address. Let your router always give the light the same one.
3. Press **Add**. The new light opens, and you can choose an effect.

LedFx asks many devices how many LEDs they have. For the others, type the **Number of
LEDs**: with too low a number, the last ones stay dark.

## Which type is mine?

| You have | Choose |
|---|---|
| A strip or matrix with WLED | **WLED**. LedFx reads the number of LEDs and the size of a matrix from it. If it is older than WLED 0.13, set **How LedFx sends to WLED** to UDP |
| Philips Hue | **Philips Hue**, through its bridge: see [Philips Hue](../devices/hue.md) |
| Keyboard, fans or RAM with lights | **OpenRGB**, through its server: see [OpenRGB](../devices/openrgb.md) |
| LIFX, Nanoleaf, Govee, Twinkly, Twinkly Squares | The type with that name: see [Devices](../devices/index_devices.rst) |
| A bulb or controller that uses the MagicHome app | **Zengge / MagicHome** |
| A strip on the pins of a Raspberry Pi | **Raspberry Pi SPI (WS281x)**: see [its page](../devices/spi_ws281x.md) |
| A strip on an Arduino, over USB | **Adalight** |
| ESPixelStick | **DDP**: it needs no settings for it beyond [choosing DDP as its input](https://github.com/forkineye/ESPixelStick/wiki/Supported-Inputs-and-Outputs#ddp) |
| Stage lights, or another LED controller | **DDP** if it takes that, else **Art-Net** or **E1.31 (sACN)**: see [DDP](../devices/ddp.md), [Art-Net](../devices/artnet.md) and [E1.31 (sACN)](../devices/sacn.md) |
| No lights yet | **Dummy**: you see the effects on the screen only |

## Make your own strip

No LEDs yet? You can put a strip together yourself, with a small controller that runs
[WLED](https://kno.wled.ge/):

![LedFx on a computer sends over Wi-Fi to a WLED controller, which has an LED strip](../_static/topology.png)

| You need | For a first strip |
|---|---|
| An LED strip whose LEDs can each have their own color | WS2812B, 5 volts, 1 meter with 60 LEDs |
| A controller | A board with an ESP32. WLED's makers [advise against an ESP8266](https://kno.wled.ge/basics/getting-started/) for something new |
| A power supply for both | 5 volts, 4 amps |
| Something to connect the wires | Soldering iron and solder |

1. With the power supply unplugged, connect it to the strip and to the controller, and the
   controller to the strip. [WLED's guide](https://kno.wled.ge/basics/getting-started/) and its
   [wiring pictures](https://kno.wled.ge/basics/wiring-guides/) show how. Give the
   strip its power from the power supply. A pin of the board is only for a few LEDs, that take
   [less than 1 amp](https://kno.wled.ge/features/settings/).
2. [Install WLED](https://kno.wled.ge/basics/install-binary/) on the controller, and connect it to
   your Wi-Fi.
3. In WLED, open **Config**, then **LED & Hardware**, which older versions call **LED Preferences**.
   - Set the type of the LEDs, the pin that the strip's data wire is on, and the number of LEDs.
     LedFx takes the number from WLED: with too low a one, the last LEDs stay dark.
   - Leave **Enable automatic brightness limiter** on, and set **Maximum PSU Current** to no more than
     your power supply gives: 4 amps are 4000 mA. WLED starts with 850 mA, which keeps the strip dim.
4. Open WLED's own page on the computer that LedFx runs on. If you can switch the strip on there,
   LedFx can use it too.

### A longer strip

WLED counts 55 mA for each WS2812B at full white. So 60 LEDs take 3.3 amps, and 5 meters with 300
LEDs take 16.5 amps. That much current makes thin wires hot, and can start a fire. So a longer strip
needs more than a bigger power supply:

- Wires that are thick enough, and fuses. [WLED's calculator](https://wled-calculator.github.io/) says
  which.
- From about 150 LEDs on, power at more than one place of the strip.
- **Maximum PSU Current** in WLED, as above. WLED then makes the strip darker, before it takes more.

Read [WLED's tips for wiring](https://kno.wled.ge/advanced/wiring/) before you buy the parts. On
[Discord](https://discord.gg/xyyHEquZKQ) others can help you with it.

## It doesn't light up

- **Devices** says whether LedFx reaches the device. If it is offline, it says why.
- Choose an effect that needs no sound, such as **Rainbow**. If that shows, look at the
  [sound](../settings/directing_audio.md) next.
- Two lights that use the same LEDs can't be on at once. The card of the one that is off
  says which one took over.
- The colors are there, but they stutter: see
  [Lights that stutter or lag](../troubleshoot/network.md).
