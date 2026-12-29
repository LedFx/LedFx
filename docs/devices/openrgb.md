# OpenRGB

[OpenRGB](https://openrgb.org/) controls the lights of keyboards, fans, RAM and other
parts of a computer. LedFx reaches them through OpenRGB's server.

## Setup

1. In OpenRGB, open the **SDK Server** tab and press **Start Server**. OpenRGB has to
   keep running.
2. In LedFx, open **Devices** and press **Add a device**. If OpenRGB runs on the same
   computer as LedFx, it can be under **Found on your network** already: press **Choose**.
   Otherwise choose **OpenRGB**, type the address of the computer that OpenRGB runs on, and
   press **Add**. `127.0.0.1` is the computer that LedFx runs on.
3. The page of the server opens. **What you can add from it** lists what OpenRGB sees: press
   **Add** at what you want. LedFx makes a light for each. **Also make a light for each
   zone** gives the parts of it, such as each fan on a controller, a light of their own.

## When something is wrong

- **The server is offline.** Is it started, and is the address right? On another computer,
  its firewall has to let port 6742 through. LedFx tries again every minute.
- **Nothing is behind it.** OpenRGB has found no devices. Look for them in OpenRGB first,
  then press **Search again**.
- **The wrong thing lights up.** **Device number in OpenRGB** says which of its devices
  this is. The first is 0. LedFx stays with a device when OpenRGB numbers it anew: see
  [Finding devices](finding_devices.md).
- **Some LEDs stay dark.** LedFx asks OpenRGB for the number of LEDs only when you add
  the device. If it changes in OpenRGB later, change it on the device's page too.
