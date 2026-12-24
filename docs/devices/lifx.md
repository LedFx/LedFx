# LIFX Device

**LIFX** smart lighting products connect directly to your Wi-Fi network without requiring a hub. LedFx provides comprehensive support for all LIFX device types including single bulbs, multizone strips, and 2D matrix devices.

Something to keep in mind about LIFX's matrix products: they are heavily diffused. If you're trying to display text or anything that requires sharpness between pixels, find something else. However, if you want really good plasma or lava-lamp-style effects, this is the hardware for you.

## Supported Devices

LedFx supports the full range of LIFX products through the [lifx-async](https://github.com/Djelibeybi/lifx-async) library:

| Device Type          | Examples                            | Zones          | Notes                  |
| -------------------- | ----------------------------------- | -------------- | ---------------------- |
| **Single Bulbs**     | LIFX A19, BR30, GU10, Mini          | 1              | Single color output    |
| **Multizone Strips** | LIFX Z Strip, Beam, Neon, String    | Varies (8-120) | Per-zone color control |
| **Matrix Devices**   | LIFX Tile, Candle, Path, Spot, Luna | Varies         | Full 2D matrix support |
| **Ceiling Lights**   | LIFX Ceiling (64 or 128 zones)      | 64-128         | Full 2D matrix support |
| **Mirror**           | LIFX Mirror                         | 50             | Front and back strips  |

```{tip}
The LIFX Candle, Path, and Spot are matrix devices, but with very few actual pixels. For example, the Path and Spot are 2x3. They create nice smooth mixes, but can't really display things like equalizers or text.
```

### LIFX Mirror

The LIFX Mirror has two rings of 25 zones each: a front ring facing the room and a back ring facing the wall. LedFx adds the Mirror as a single 50-pixel device (front zones first, then back zones) and also creates two 25-pixel strip virtuals, **`<name>-Front`** and **`<name>-Back`**, so each ring can run its own effect. Each ring is a closed loop around the mirror's capsule-shaped edge, so its first and last pixels sit next to each other. LedFx reverses the back ring so that both rings run in the same direction: the same effect on `<name>-Front` and `<name>-Back`, or on a virtual that spans both, moves the same way around each ring. To have the back ring run the other way, turn on **Reverse** for its segment.

### Several LIFX Tiles

LedFx draws one picture over all the tiles of a chain, laid out as you arranged them in the LIFX app, and turns it for tiles that hang sideways or upside down. The picture is as large as the smallest rectangle around all the tiles, so where there is space between them, the pixel count includes pixels that no tile shows.

Tiles that you have not arranged in the LIFX app yet stand side by side in the picture, in the order of the chain. So do tiles that are more than 15 tile widths apart. After you arrange them, restart LedFx.

## Key Features

### Auto-Detection

LedFx automatically detects your LIFX device type when you add it, including number of zones, or the matrix dimensions.

## Setup

### Let LedFx find it

LedFx looks for LIFX lights by itself. Open **Devices** and press **Add a device**: they
are under **Found on your network**, where you press **Add**. **Search** looks at once, and then says **Search again**.

Are your lights in another network, such as a VLAN? Then change **LIFX broadcast address**
under **Settings**, **Advanced**, to the broadcast address of that network. **LIFX search
(seconds)** says how long LedFx waits for an answer.

### Manual Setup

If LedFx doesn't find your light, add it by hand.

#### Finding Your LIFX Device IP Address

LIFX devices connect directly to your Wi-Fi network. To find the IP address, check your router's DHCP client list for devices with "LIFX" in the name.

```{tip}
Reserve a static IP address for your LIFX device in your router's DHCP settings. This ensures the device always has the same IP address after power cycles.
```

#### Adding a LIFX Device Manually

1. Open **Devices**, press **Add a device** and choose **LIFX**
2. Type a name and the IP address
3. Press **Add device**

LedFx will automatically:

- Connect to the device
- Detect the device type (bulb, strip, or matrix)
- Query the zone/pixel count
- For matrix devices, discover the grid dimensions

## Device Configuration

### Parameters

| Parameter        | Description                            | Default  |
| ---------------- | -------------------------------------- | -------- |
| **Name**         | Friendly name for the device           | Required |
| **IP address**   | IPv4 address of the LIFX device        | Required |
| **Pixel Count**  | Number of zones/pixels (auto-detected) | 1        |
| **Refresh Rate** | Target FPS for effect updates          | 30       |

### Refresh Rate Recommendations

LedFx uses an optimized animation module for multizone strips and matrix devices, enabling higher frame rates:

| Device Type      | Max FPS  | Notes                                         |
| ---------------- | -------- | --------------------------------------------- |
| Single Bulbs     | 20       | Capped to prevent visible strobing            |
| Multizone Strips | No limit | Push as high as your network or device allows |
| Matrix Devices   | No limit | Push as high as your network or device allows |

The default refresh rate is 30 FPS. Single bulbs are automatically capped at 20 FPS to prevent strobing. For strips and matrix devices, you can increase the rate as high as your WiFi network or LIFX device can handle.

## Technical Details

### Device Type Detection

When a LIFX device is added, LedFx queries the device to determine its type. If a LIFX device has multiple zones, each zone gets its own color and brightness value.

| Device Type    | Examples                                                       |
| -------------- | -------------------------------------------------------------- |
| Light          | A19/A21, B22, BR30, E12, E14, E26, E27, GU10, PAR38, Downlight |
| MultiZoneLight | LIFX Z, Lightstrip, Beam, Neon Flex, String                    |
| MatrixLight    | LIFX Tile, Candle, Path, Spot, Luna, Tube                      |
| CeilingLight   | LIFX Ceiling (Round), Ceiling 26" (Capsule)                    |
| MirrorLight    | LIFX Mirror                                                    |

The detected type, serial number, and device class are saved to configuration for faster subsequent connections.

### Animation Module

LedFx uses the `lifx-async` animation module for high-performance frame delivery to multizone strips and matrix devices. This provides optimized packet handling for smooth animations and higher achievable frame rates.

However, if your WiFi is busy or saturated, performance may degrade. Also note that older LIFX devices have less capable microcontrollers, so their top speed can be limited. You may have to play with FPS values to find a happy medium.

Older controllers are also very picky when it comes to Wi-Fi antenna orientation. If you're experiencing stuttering playback, try rotating the controller box (particularly on older LIFX Z, Beam and String) to better orient it with the closest Wi-Fi access point.

### Color Conversion

LedFx effects output RGB values which are converted to LIFX's HSBK (Hue, Saturation, Brightness, Kelvin) format using NumPy vectors within the LIFX driver for LedFx.

## Troubleshooting

### Device Not Found

If LedFx cannot find your LIFX device:

1. Verify the device is powered on and connected to Wi-Fi
2. Check the IP address is correct (use the LIFX app to confirm)
3. Ensure your computer and LIFX device are on the same network/VLAN
4. Check for firewall rules blocking UDP traffic

### Strobing or Flickering

If effects appear to strobe or flicker:

1. Lower the refresh rate (try 15-20 FPS)
2. Ensure only one application is controlling the device
3. Check your Wi-Fi signal strength to the device

### Matrix Dimensions Incorrect

For matrix devices showing wrong dimensions:

1. Power cycle the LIFX device
2. For several LIFX Tiles, arrange them in the LIFX app as they hang on the wall
3. Restart LedFx: it reads the arrangement when it starts

## Further Information

- [LIFX Developer Documentation](https://lan.developer.lifx.com/)
- [lifx-async Library](https://github.com/Djelibeybi/lifx-async)
- [LedFx Discord](https://discord.gg/xyyHEquZKQ) - For support and feedback
