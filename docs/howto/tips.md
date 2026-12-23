# Tips and Tricks

A random collection of tips and tricks on various interesting or ill-advised things!

Know something not captured here, that could help your fellow LedFx users lost in the wildeness of complexity? Then please raise a PR, building the docs is easy in vscode! See [Document Development](../README.md)

Further reading
- [Misc Troubleshooting](../troubleshoot/trouble.md)
- [Network and Performance Troubleshooting](../troubleshoot/network.md)

![You think your lost!](../_static/howto/tips/desert.jpg)

## Previews on the page

The page asks for as many pixels as it can show, so there is nothing to set. On a small
computer that has to work hard, lower **Most preview frames per second** under
**Settings**, **Advanced**, or press **Pause previews** in the menu. Your lights
keep their own frame rate.

## WLED and pixel counts

There are two main things to be aware of with FPS performance in WLED

Note that this is in a strong and stable network environment. If you are seeing poor FPS performance, question your networking choices first!

### One-Wire LED Protocol

WLED in most cases uses a 800,000 Hz ( 800 KHz ) bit bash serial protocol on a single wire to set pixel colors.

The implication is that the max FPS on a single pin is constrained by this limit where

FPS = 800 KHz / 24 or 32 bits per LED / Number of pixels

24 or 32 bits per LED depends on common RGB or RGBW type strips, but can be even more with modern RGBWW implementations

Lets cap the max FPS at 62 for the purposes of this discussion, this is the default configuration for LedFx

The graph of max physical FPS vs LED count is therefore

![Ye cannae change the laws of physics!](../_static/howto/tips/one_wire_crunch.png)

### ESP32 CPU constraint

OK, so just put 400 pixels on each pin! Well that works well, but only goes so far.

Testing such a configuration on a Quinled digocta gives the following curve on a 24 bit strip taken in this case from a large format seed pixel curtain built in 400 pixel sections out to 1600 pixels.

Each section was on its own pin. This graph has been validated by various other observations.

As a rule of thumb for every 100 pixels added you lose a frame of FPS.

![I'm giving her all she's got, Captain!](../_static/howto/tips/cpu_crunch.png)

Note its important to start winding down the DDP rate ( the LedFx target FPS ) at high LED counts to avoid overwhelming the endpoint with more frames than it can render, and losing even more frames again! Hence the blue line, which capture it was important to start reducing LedFx target FPS at 1400 LEDs.

For more info read

[QuinLed Max Addressable LEDs](https://quinled.info/2021/03/23/max-amount-of-addressable-leds/)

[WLED Multistrip Support](https://kno.wled.ge/features/multi-strip/)
