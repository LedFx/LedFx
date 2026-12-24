# Lighting desk (DMX, SoundSwitch)

The **Lighting desk (DMX)** integration lets an external DMX source drive LedFx in
real time. It was built for [SoundSwitch](https://www.soundswitch.com/), but
works with any controller that can emit
[Art-Net](https://art-net.org.uk/) (QLC+, lighting consoles, DMX-over-Art-Net
software, etc.).

The key idea: you do **not** need any extra hardware or a separate bridge.
SoundSwitch can output Art-Net over the network **at the same time** as it
drives your real fixtures through its USB-DMX interface. LedFx simply listens
to that Art-Net stream and maps DMX channels to LedFx actions.

## What you can do with it

- **Press a pad**: a button on the desk presses a [colour pad](../guide/colour_pads.md), and
  the lights of its set get that colour until the button is let go.
- **Give a colour**: faders for red, green and blue give your effects their colour, while
  they go on.
- **Be a lamp**: a light shows the desk's colour instead of its effect, with a dimmer. A
  dimmer at 0 is black. The effect is back when the desk stops sending. The light needs an
  effect that runs, or it shows nothing.

In the API these are the mapping types `trigger`, `color` and `fixture`, and a set of
pads is a *pad set* (a *venue* in API v1). A mapping of type `fixture` has one setting
that the page doesn't show: with a `strobe_probability` below 1, a light leaves out some
of the flashes when the dimmer strobes, so several of them don't flash in step.

## Step 1 &mdash; Enable Art-Net output in SoundSwitch

In SoundSwitch, add an **Art-Net** output **in addition to** your existing
USB-DMX interface, and mirror the universe(s) you want LedFx to see:

- **Destination IP:** `127.0.0.1` (loopback &mdash; LedFx runs on the same PC).
  If LedFx runs on another machine, use that machine's IP instead.
- **Universe:** match the universe(s) your fixtures / buttons use. Note
  whether SoundSwitch numbers universes from 0 or 1 &mdash; LedFx mappings use
  the raw Art-Net Port-Address (0-based) by default.
- Keep your USB-DMX interface enabled so your real fixtures are unaffected.

> SoundSwitch's "signal" is just DMX. By mirroring it over Art-Net you get a
> clean, documented copy of exactly what your faders and buttons are sending.

## Step 2 &mdash; Add the lighting desk in LedFx

1. Open **Settings**, press **Add an integration** and choose **Lighting desk (DMX)**.
2. Press **Connect**. The settings fit most desks. Under **Advanced**:
   - **Listen on** (`0.0.0.0`) takes Art-Net from any machine on your network. Use
     `127.0.0.1` if SoundSwitch runs on the same machine.
   - **Port** (`6454`) is the one that Art-Net uses. Only one program on a computer can
     listen there. If another one does, the log says that the port is in use.
   - **Changes per second** (60) is how often LedFx takes what the desk sends.
   - **Seconds until a desk counts as gone** (5): after that, the lights go back to their
     effects. Some programs repeat DMX that does not change only every 4 seconds: with a
     lower value the lights then go back and forth.
   - **Keep the last colour when the desk stops** leaves the lights as they are instead.

## Step 3 &mdash; Choose what the desk does

On the page of the integration, add something for the desk to do. Choose one of these, and
then press that button on the desk, or move the first of its faders up: the one for red, or
for a lamp the dimmer. The numbers fill in by themselves.

| What it does | On the desk | In LedFx |
|---|---|---|
| **Press a pad** | A button | A set of [colour pads](../guide/colour_pads.md) and one of its pads. The pad is on as long as the button is |
| **Give a colour** | The faders for red, green and blue | A light or a set of pads. The effects go on, in the colour that the desk sends |
| **Be a lamp** | A dimmer, and red, green and blue | A light. It shows the desk's colour instead of its effect, as long as the desk sends |

The numbers of the faders after the first one are taken to follow it, unless you change
them. If nothing comes from the desk yet, you can type the numbers.

## Tips

- You can go on using the page beside the desk. A pad that you press by hand stays on
  when the button on the desk is let go.
- To keep your lights for a moment without the desk, switch **The desk has the lights** off
  on the page of the integration. SoundSwitch stays connected.
- For one set of pads or one light, switch **Lighting desk** off on its page. For a set of
  pads that also ends the colour of its pad; for a light, a pad that you pressed by hand
  stays.
- If a channel is already high when LedFx starts, it will **not** auto-fire;
  LedFx waits for a fresh low&rarr;high edge. A mapping that you save or switch
  on while its channel is high does fire at once.
- LedFx keeps the pauses when it restarts. An older version of LedFx doesn't
  know them: after going back to one, everything follows DMX again.
- Art-Net has no password: anyone on your network can send it. If two machines
  send the same universe, LedFx follows the first one until it has been silent
  for 4 seconds, and says so in the log.

## Optional: wireless / USB DMX input

The same mapping engine is transport-agnostic. A future option is to capture
physical or wireless DMX with a USB DMX-input interface and feed it to the
same mappings &mdash; useful if you would rather add LedFx as another
"fixture" in SoundSwitch and steer it with a DMX wash channel.
