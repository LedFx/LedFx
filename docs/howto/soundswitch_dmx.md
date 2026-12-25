# Lighting desk (DMX, SoundSwitch, QLC+)

You have a lighting desk, or a program such as SoundSwitch or QLC+, and LedFx beside it. There
are three ways to use them together:

| You want | Who has the LEDs |
|---|---|
| Buttons and faders of the desk to change what LedFx shows: [the desk controls LedFx](#the-desk-controls-ledfx) | LedFx, all the time |
| Your other lamps to follow LedFx's scenes: [LedFx controls QLC+](#ledfx-controls-qlc) | LedFx has the LEDs, QLC+ has its lamps |
| Now the desk to light a WLED, now LedFx: [both send to the same WLED](#both-send-to-the-same-wled) | Whoever sends. You have to hand them over by hand |

Choose one of the first two if you can: each light then always gets its colors from one
program, and nothing has to be handed over.

## The desk controls LedFx

The **Lighting desk (DMX)** integration lets an external DMX source drive LedFx in
real time. It was built for [SoundSwitch](https://www.soundswitch.com/), but
works with any controller that can emit
[Art-Net](https://art-net.org.uk/) (QLC+, lighting consoles, DMX-over-Art-Net
software, etc.).

The key idea: you do **not** need any extra hardware or a separate bridge.
SoundSwitch can output Art-Net over the network **at the same time** as it
drives your real fixtures through its USB-DMX interface. LedFx simply listens
to that Art-Net stream and maps DMX channels to LedFx actions.

### What you can do with it

- **Press a pad**: a button on the desk presses a [color pad](../guide/color_pads.md), and
  the lights of its set get that color until the button is let go.
- **Give a color**: faders for red, green and blue give your effects their color, while
  they go on.
- **Be a lamp**: a light shows the desk's color instead of its effect, with a dimmer. A
  dimmer at 0 is black. The effect is back when the desk stops sending. The light needs an
  effect that runs, or it shows nothing.

In the API these are the mapping types `trigger`, `color` and `fixture`, and a set of
pads is a *pad set* (a *venue* in API v1). A mapping of type `fixture` has one setting
that the page doesn't show: with a `strobe_probability` below 1, a light leaves out some
of the flashes when the dimmer strobes, so several of them don't flash in step.

### Step 1 &mdash; Send Art-Net to LedFx

#### From SoundSwitch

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

#### From QLC+

Give a universe of QLC+ an output of its [Art-Net plugin](https://docs.qlcplus.org/v5/plugins/art-net):

- **IP address:** that of the computer LedFx runs on. Otherwise QLC+ sends to every device in
  your network.
- **Art-Net Universe:** LedFx uses this number. QLC+ counts from 1 and Art-Net from 0, so
  universe 1 of QLC+ is universe 0 here, unless you change it.
- **On one computer:** use `127.0.0.1`, and start LedFx before QLC+. Otherwise QLC+ takes the
  port that LedFx has to listen on.

QLC+ goes on sending as long as it runs, also when nothing changes. So **Press a pad** is the
best choice for it in step 3: the lights are back to their own colors when the button is off.
With **Give a color** and **Be a lamp** they keep the desk's color, or stay black, until you close
QLC+ or switch **Lighting desk** off in LedFx.

### Step 2 &mdash; Add the lighting desk in LedFx

1. Open **Settings**, press **Add an integration** and choose **Lighting desk (DMX)**.
2. Press **Add**. The settings fit most desks. Under **Advanced**:
   - **Listen on** (`0.0.0.0`) takes Art-Net from any machine on your network. Use
     `127.0.0.1` if SoundSwitch runs on the same machine.
   - **Port** (`6454`) is the one that Art-Net uses. Only one program on a computer can
     listen there. If another one does, the log says that the port is in use.
   - **Changes per second** (60) is how often LedFx takes what the desk sends.
   - **A desk is gone after (seconds)** (5): after that, the lights go back to their
     effects. Some programs repeat DMX that does not change only every 4 seconds: with a
     lower value the lights then go back and forth.
   - **Keep the last color when the desk stops** leaves the lights as they are instead.

### Step 3 &mdash; Choose what the desk does

On the page of the integration, add something for the desk to do. Choose one of these, and
then press that button on the desk, or move the first of its faders up: the one for red, or
for a lamp the dimmer. The numbers fill in by themselves.

| What it does | On the desk | In LedFx |
|---|---|---|
| **Press a pad** | A button | A set of [color pads](../guide/color_pads.md) and one of its pads. The pad is on as long as the button is |
| **Give a color** | The faders for red, green and blue | A light or a set of pads. The effects go on, in the color that the desk sends |
| **Be a lamp** | A dimmer, and red, green and blue | A light. It shows the desk's color instead of its effect, as long as the desk sends |

The numbers of the faders after the first one are taken to follow it, unless you change
them. If nothing comes from the desk yet, you can type the numbers.

### Tips

- You can go on using the page beside the desk. A pad that you press by hand stays on
  when the button on the desk is let go.
- To keep your lights for a moment without the desk, switch **Lighting desk** off
  on the page of the integration. SoundSwitch stays connected.
- For one set of pads or one light, switch **Lighting desk** off on its page. For a set of
  pads that also ends the color of its pad; for a light, a pad that you pressed by hand
  stays.
- If a channel is already high when LedFx starts, it will **not** auto-fire;
  LedFx waits for a fresh low&rarr;high edge. A mapping that you save or switch
  on while its channel is high does fire at once.
- LedFx keeps the pauses when it restarts. An older version of LedFx doesn't
  know them: after going back to one, everything follows DMX again.
- Art-Net has no password: anyone on your network can send it. If two machines
  send the same universe, LedFx follows the first one until it has been silent
  for 4 seconds, and says so in the log.

### Optional: wireless / USB DMX input

The same mapping engine is transport-agnostic. A future option is to capture
physical or wireless DMX with a USB DMX-input interface and feed it to the
same mappings &mdash; useful if you would rather add LedFx as another
"fixture" in SoundSwitch and steer it with a DMX wash channel.

## LedFx controls QLC+

A scene or an effect that starts in LedFx presses buttons and moves sliders in QLC+, so your DMX
lamps go along with your LEDs.

1. Start QLC+ 5.2 or newer with its web interface: `qlcplus5 --web`. Leave out `--web-auth`, as
   LedFx can't log in. Without a login, everybody on your network can use that page, so don't do
   this on a network that you share with strangers.
2. In LedFx, open **Settings**, press **Add an integration** and choose **QLC+**. Type the
   **Address** of the computer that QLC+ runs on, and press **Add**.
3. Under **What starts what**, press **Add**. Choose under **When** what happens in LedFx, such as
   a scene that starts.
4. Under **QLC+ gets**, tick the buttons and sliders of its Virtual Console, and say what each one
   gets. Press **Save**.

A press turns a toggle button on, or off when it is on. If you start the same scene twice, the
second time turns it off again.

## Both send to the same WLED

A WLED shows whatever arrives, and doesn't ask who sent it. When LedFx and a desk send to it at the
same time, it flickers between the two. So let only one of them send:

- **The desk's turn:** switch the light off in LedFx, on its card. To give away all lights at once,
  switch **Send to the lights** off under **Settings**. If **Dark when a light stops** is on there,
  switch that off first, or LedFx goes on sending black.
- **LedFx's turn:** stop the desk from sending first, and then switch the light, or **Send to the
  lights**, on again. A desk at zero still sends: black. QLC+ stops when you take the output away
  from its universe, or close it.
- **Nobody's turn:** when nothing arrives any more, the WLED goes back to its own effect, usually
  after 2.5 seconds. That is the **Timeout** in WLED's settings, under **Sync Interfaces**.

QLC+ sends again every 2 seconds, even when nothing changes. That is why a WLED doesn't go back by
itself while QLC+ is open.
