# OpenRGB

[OpenRGB](https://openrgb.org/) controls the lighting on keyboards, fans, RAM and other
parts of a computer. LedFx controls them through OpenRGB's server.

## Setup

1. In OpenRGB, open the **SDK Server** tab and press **Start Server**. OpenRGB has to
   stay running.
2. In LedFx, open **Devices** and press **Add a device**. If OpenRGB is running on the same
   computer as LedFx, it may already be under **Found on your network**: press **Choose**.
   Otherwise choose **OpenRGB**, type the address of the computer that OpenRGB runs on, and
   press **Add**. `127.0.0.1` means the computer that LedFx runs on.
3. The server's page opens. **What you can add from it** lists what OpenRGB can see: press
   **Add** next to what you want. LedFx creates a light for each one. **Also make a light for each
   zone** gives each part, such as each fan on a controller, its own light.

## When something is wrong

- **The server is offline.** Has it been started, and is the address right? If it's on another computer,
  that computer's firewall has to let port 6742 through. LedFx tries again every minute.
- **Nothing is behind it.** OpenRGB hasn't found any devices. Look for them in OpenRGB first,
  then press **Search again**.
- **The wrong thing lights up.** **Device number in OpenRGB** sets which OpenRGB device
  this is, starting from 0. LedFx keeps track of a device when OpenRGB renumbers it: see
  [Finding devices](finding_devices.md).
- **Some LEDs stay dark.** LedFx asks OpenRGB for the number of LEDs only when you add
  the device. If it changes in OpenRGB later, change it on the device's page too.
