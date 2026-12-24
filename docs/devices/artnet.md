# Artnet Device

**Artnet** is a common implementation of DMX over Ethernet. It is widely
used in the lighting industry and is supported by a large variety of
devices.

For more information, see [Art-Net on
Wikipedia](https://en.wikipedia.org/wiki/Art-Net).

The ways of Artnet are varied and unstructured. LedFx users, with real world needs have led to some unique capability in LedFx to support Artnet for

- **RGB Reordering**
- **RGBA / RGBW White channel support**
- **Multiple devices in one universe with bespoke pre and post amble bytes**

The challanges here are specifc to Artnet, so hopefully if you have read this far, you recognise the need and can wield these for your unique problems.

LedFx [finds Art-Net nodes](finding_devices.md) by itself, with their address and first
universe. It can't tell how many pixels are connected, nor in which order they take
their colors: enter that as below.

## Device Configuration

![Artnet Device Config](../_static/devices/artnet1.png)

### Generic Parameters

Many of the configuration parameters for artnet are common to any network connected devices.

These include:

- **Number of LEDs** — Number of addressable pixels in device
- **Address** — Host name or IP address of device
- **Shift along the device** — Simple offset of effect mapping into the device pixel layout
- **Frames per second** — Rate at which the effect will be updated and pushed towards the device
- **Port** — IP port that will be used for transmitted packets, under **Advanced**. Default 6454

### Artnet Specific Parameters

Most devices need only the universe, and perhaps the color order and the white LEDs. The others are under **Advanced**.

- **Universe** — The first DMX universe of the device
- **Channels in a universe** — How many channels of each universe the device uses
- **First channel** — Starting DMX channel address
- **Even number of channels** — Some receivers require even packets, so it can be enforced with this option

#### Color order

As some artnet devices have uncommon RGB ordering and it is not possible to cofigure the device itself to deal with the reordering, users have sort a way to have LedFx handle color channel ordering.

Note this is a specific feature for Artnet, in general endpoint devices should follow their defined protocols, and abstract RGB ordering away.

The default order is `RGB`, but all 6 possible combinations can be chosen from.

`RGB, RBG, GRB, GBR, BRG, BGR`


#### White LEDs

Some artnet devices will support a white channel, also sometimes referred to as amber channel, hence RGBW or RGBA

The **White LEDs** option can be used to add the optional white channel and select the preferred alogrithmic handling. The color order will still be observed.

- **None** - No white channel, pixel encoding is RGB only.
- **Zero** - A white channel is added, but always value zero.
- **Brighter** - The lowest common value of RGB channels will be used for the white channel, RGB channels will remain their original value. This gives a bright rendering making use of the white channel LEDs.
- **Accurate** -- The lowest common value of RGB channels will be used for the white channel, RGB channels will then be reduced by this value. This give the most accurate color representation.

#### Channels before and after the LEDs

To support Artnet devices, it is important to be able to set fixed
values in channels that can be positioned before or after the RGB data,
for example, to control brightness.

In LedFx, these values can only be static, but the simple implementation
of **Channels before the LEDs** and **Channels after the LEDs** supports most simple devices.
Both fields can be treated as comma or
space-separated values from the `uint8` range (0-255).

##### Common Use Cases

1. **Single Pixel RGB Device with Brightness Before RGB Data:**
   - Set **Channels before the LEDs** to `255` for maximum brightness and leave **Channels after the LEDs** empty.
   - The resulting channel data sent to the Artnet device universe will be in the format:
     ```
     [255, R, G, B]
     ```

2. **Single Pixel RGB Device with Brightness After RGB Data:**
   - Set **Channels after the LEDs** to `255` for maximum brightness and leave **Channels before the LEDs** empty.
   - The resulting channel data sent to the Artnet device universe will be in the format:
     ```
     [R, G, B, 255]
     ```

3. **Pixel RGB Device with Brightness and Additional Channels:**
   - Set **Channels before the LEDs** to `255, 0, 0, 0` for maximum brightness with other channels turned off. Leave **Channels after the LEDs** empty.
   - The resulting channel data sent to the Artnet device universe will be in the format:
     ```
     [255, 0, 0, 0, R, G, B]
     ```

#### LEDs for each device

It is common to have multiple Artnet devices on one universe with the
same channel format. Each device requires its own channels before and after the LEDs.
The **LEDs for each device** field (`pixels_per_device`) can be set to the number of pixels assigned to
each device. LedFx will then consume that number of pixels serially,
wrapping each set with the channels before and after until all pixels
are used. Any leftover pixels are ignored.

If `pixels_per_device` is set to `0`, all pixels are sent to the first
device, wrapped with the channels before and after.

##### Examples

**Configuration:**
- **Number of LEDs:** 6
- **Channels before the LEDs:** `255`
- **Channels after the LEDs:** `0, 0`

**Results:**

With `pixels_per_device` set to `0`:

    [255, RGB1, RGB2, RGB3, RGB4, RGB5, RGB6, 0, 0]

With `pixels_per_device` set to `1` (6 endpoints with 1 pixel each):

    [255, RGB1, 0, 0, 255, RGB2, 0, 0, 255, RGB3, 0, 0, 255, RGB4, 0, 0, 255, RGB5, 0, 0, 255, RGB6, 0, 0]

With `pixels_per_device` set to `2` (3 endpoints with 2 pixels each):

    [255, RGB1, RGB2, 0, 0, 255, RGB3, RGB4, 0, 0, 255, RGB5, RGB6, 0, 0]

With `pixels_per_device` set to `3` (2 endpoints with 3 pixels each):

    [255, RGB1, RGB2, RGB3, 0, 0, 255, RGB4, RGB5, RGB6, 0, 0]

With `pixels_per_device` set to `4` (1 endpoint with 4 pixels, last 2 pixels
dropped):

    [255, RGB1, RGB2, RGB3, RGB4, 0, 0]
