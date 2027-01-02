# Lighting desk (DMX, SoundSwitch, QLC+)

If you have a lighting desk, or a program such as SoundSwitch or QLC+, alongside LedFx, there
are three ways to use them together:

| You want | Who controls the LEDs |
|---|---|
| The desk's buttons and faders to change what LedFx shows: [the desk controls LedFx](#the-desk-controls-ledfx) | LedFx, all the time |
| Your DMX lights to follow LedFx's scenes: [LedFx controls QLC+](#ledfx-controls-qlc) | LedFx controls the LEDs, QLC+ the DMX lights |
| To light a WLED sometimes from the desk, sometimes from LedFx: [both send to the same WLED](#both-send-to-the-same-wled) | Whichever one is sending. You switch between them by hand |

Choose one of the first two if you can: each light then always gets its colors from the same
program, and you never have to switch.

## The desk controls LedFx

The **Lighting desk (DMX)** integration lets an external DMX source drive LedFx in
real time. It was built for [SoundSwitch](https://www.soundswitch.com/), but
works with any controller that can send
[Art-Net](https://art-net.org.uk/) (QLC+, lighting consoles, DMX-over-Art-Net
software, etc.).

You **don't** need any extra hardware or a separate bridge.
SoundSwitch can send Art-Net over the network **at the same time** as it
drives your real lights through its USB-DMX interface. LedFx just listens
to that Art-Net stream and turns DMX channels into LedFx actions.

### What you can do with it

- **Press a pad**: a button on the desk presses a [color pad](../guide/color_pads.md), and
  the lights in its set turn that color until the button is released.
- **Give a color**: faders for red, green and blue set the color of your effects, which
  keep running.
- **Plain color**: a light shows only the desk's color and brightness, without its effect. A
  dimmer at 0 means black. The effect comes back when the desk stops sending. The light needs a
  running effect, or it shows nothing.

### Step 1 &mdash; Send Art-Net to LedFx

#### From SoundSwitch

SoundSwitch can send Art-Net [from version 2.1](https://support.soundswitch.com/en/support/solutions/articles/69000847590-soundswitch-connecting-third-party-visualizers-using-art-net).
Turn it on in its settings, next to your USB-DMX interface, and leave the interface on: your DMX lights then keep
working as before.

- **Where to send it:** `127.0.0.1` if LedFx is running on the same computer. Otherwise, the IP address of the computer
  LedFx runs on.
- **Universe:** the universes with your DMX lights and buttons. LedFx counts from 0, so in a program that counts from 1,
  the number is one higher.

#### From QLC+

In QLC+, give a universe an output from its [Art-Net plugin](https://docs.qlcplus.org/v5/plugins/art-net):

- **IP address:** the address of the computer LedFx runs on. Otherwise QLC+ sends to every device on
  your network.
- **Art-Net Universe:** LedFx uses this number. QLC+ counts from 1 and Art-Net from 0, so
  QLC+'s universe 1 is universe 0 here, unless you change it.
- **On one computer:** use `127.0.0.1`, and start LedFx before QLC+. Otherwise QLC+ takes the
  port LedFx needs to listen on.

QLC+ keeps sending as long as it's running, even when nothing changes. So **Press a pad** is the
best choice for it in step 3: the lights go back to their own colors when the button is off.
With **Give a color** and **Plain color**, they keep the desk's color, or stay black, until you close
QLC+ or switch off **Lighting desk** in LedFx.

### Step 2 &mdash; Add the lighting desk in LedFx

1. Open **Settings**, press **Add an integration** and choose **Lighting desk (DMX)**.
2. Press **Add**. The settings suit most desks. Under **Advanced**:
   - **Listen on** (`0.0.0.0`) accepts Art-Net from any computer on your network. Use
     `127.0.0.1` if SoundSwitch runs on the same computer.
   - **Port** (`6454`) is the port that Art-Net uses. Only one program on a computer can
     listen on it. If another program already does, the log says that the port is in use.
   - **Changes per second** (60) is how often LedFx reads what the desk sends.
   - **Desk timeout (seconds)** (5): after that long, the lights go back to their
     effects. Some programs only repeat unchanged DMX every 4 seconds: with a
     lower value, the lights then flip back and forth. If your program sends DMX only when
     something changes, choose 0, which means never.

   **Keep the last color when the desk stops**, above **Advanced**, leaves the lights as they are instead.

### Step 3 &mdash; Choose what the desk does

On the integration's page, add something for the desk to do. Choose one of these, and
then press that button on the desk, or move up the first of its faders: the one for red, or
the dimmer for a plain color. The numbers fill in automatically.

| What it does | On the desk | In LedFx |
|---|---|---|
| **Press a pad** | A button | A set of [color pads](../guide/color_pads.md) and one of its pads. The pad stays on as long as the button is pressed |
| **Give a color** | The faders for red, green and blue | A light or a set of pads. The effects keep running, in the color that the desk sends |
| **Plain color** | A dimmer, and red, green and blue | A light. It shows only the desk's color and brightness, without its effect, as long as the desk is sending |

LedFx assumes that the numbers of the other faders come straight after the first one, unless
you change them. If nothing is coming from the desk yet, you can type the numbers.

### Tips

- You can keep using the page alongside the desk. A pad that you press by hand stays on
  when the button on the desk is released.
- To take your lights away from the desk for a moment, switch off **Lighting desk**
  on the integration's page. SoundSwitch stays connected.
- For just one set of pads or one light, switch off **Lighting desk** on its page. For a set of
  pads, that also ends its pad's color; for a light, a pad that you pressed by hand
  stays on.
- If a button is already held down when LedFx starts, nothing happens until you release it and
  press it again. If you save or switch on something for a button that's held down, it works at once.
- LedFx remembers these pauses when it restarts. Older versions of LedFx don't
  know about them: if you go back to one, everything follows DMX again.
- Art-Net has no password: anyone on your network can send it. If two computers
  send the same universe, LedFx follows the first one until it has been silent
  for 4 seconds, and notes this in the log.

## LedFx controls QLC+

When a scene or an effect starts in LedFx, it can press buttons and move sliders in QLC+, so your DMX
lights follow your LEDs.

1. Start QLC+ 5.2 or newer with its web interface: `qlcplus5 --web`. Leave out `--web-auth`, because
   LedFx can't log in. Without a login, anyone on your network can use that page, so don't do
   this on a network that you share with strangers.
2. In LedFx, open **Settings**, press **Add an integration** and choose **QLC+**. Type the
   **Address** of the computer that QLC+ runs on, and press **Add**.
3. Under **What QLC+ does**, press **Add**. Under **When**, choose what happens in LedFx, such as
   a scene starting.
4. Under **QLC+ gets**, tick the buttons and sliders in its Virtual Console, and set what each one
   gets. Press **Save**.

A press switches a toggle button on, or off if it's already on. If you start the same scene twice, the
second time switches it off again.

## Both send to the same WLED

A WLED shows whatever it receives, no matter who sent it. When LedFx and a desk send to it at the
same time, it flickers between the two. So only let one of them send:

- **The desk's turn:** switch off the light in LedFx, on its card. To hand over all lights at once,
  switch off **Send to the lights** under **Settings**. First switch off **Dark when a light stops**
  there, under **Advanced**: it's on unless you changed it, and while it's on, LedFx keeps sending black.
- **LedFx's turn:** first stop the desk from sending, and then switch the light, or **Send to the
  lights**, back on. A desk at zero is still sending black. QLC+ stops when you remove the output
  from its universe, or close QLC+.
- **Nobody's turn:** when nothing arrives anymore, the WLED goes back to its own effect, usually
  after 2.5 seconds. That's the **Timeout** in WLED's settings, under **Sync Interfaces**.

QLC+ resends every 2 seconds, even when nothing changes. That's why a WLED doesn't go back to its own
effect while QLC+ is open.
