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

Is yours missing? It has to be on, and on the same network as LedFx. Press **Search
now**. [Finding devices](../devices/finding_devices.md) says what LedFx can find, and what
can be in the way.

## By hand

1. Under **Choose a type**, press what you have.
2. Type its IP address under **Address**. The app of the light or your router shows it. Let your
   router always give the light the same one.
3. Press **Add**. The new light opens, and you can choose an effect.

LedFx asks many devices how many LEDs they have. For the others, type the **Number of
LEDs**: with too low a number, the last ones stay dark.

## Which type is mine?

| You have | Choose |
|---|---|
| A strip or matrix with WLED | **WLED**. If it is older than WLED 0.13, set **How LedFx sends to WLED** to UDP |
| Philips Hue | **Philips Hue**, through its bridge: see [Philips Hue](../devices/hue.md) |
| Keyboard, fans or RAM with lights | **OpenRGB**, through its server: see [OpenRGB](../devices/openrgb.md) |
| LIFX, Nanoleaf, Govee, Twinkly, Twinkly Squares | The type with that name: see [Devices](../devices/index_devices.rst) |
| A strip on the pins of a Raspberry Pi | **Raspberry Pi SPI (WS281x)**: see [its page](../devices/spi_ws281x.md) |
| ESPixelStick | **E1.31 (sACN)** |
| Stage lights, or another LED controller | **Art-Net**, **E1.31 (sACN)** or **DDP**, whichever it takes |
| No lights yet | **Dummy**: you see the effects on the screen only |

## Make your own strip

No LEDs yet? You can put a strip together yourself, with a small controller that runs
[WLED](https://kno.wled.ge/):

![LedFx on a computer sends over Wi-Fi to a WLED controller, which has an LED strip](../_static/topology.png)

| You need | For example |
|---|---|
| An LED strip whose LEDs can each have their own color | WS2812B, 5 volts, 60 LEDs a meter, 5 meters |
| A controller | A board with an ESP32 or an ESP8266 |
| A power supply for both | 5 volts, 10 amps |
| Something to connect the wires | Soldering iron and solder |

1. Connect the strip and the controller: see
   [WLED's guide](https://kno.wled.ge/basics/getting-started/).
2. [Install WLED](https://kno.wled.ge/basics/install-binary/) on the controller, and connect it to
   your Wi-Fi.
3. Open WLED's own page on the computer that LedFx runs on. If you can switch the strip on there,
   LedFx can use it too.

For most people this is the hard part. On [Discord](https://discord.gg/xyyHEquZKQ) others help you with it.

## It doesn't light up

- **Devices** says whether LedFx reaches the device. If it is offline, it says why.
- Choose an effect that needs no sound, such as **Rainbow**. If that shows, look at the
  [sound](../settings/directing_audio.md) next.
- Two lights that use the same LEDs can't be on at once. The card of the one that is off
  says which one took over.
- The colors are there, but they stutter: see
  [Network and performance](../troubleshoot/network.md).
