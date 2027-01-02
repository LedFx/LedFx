# Buttons and faders over OSC

Operate LedFx's lights with the buttons and faders of another program, a phone or a lighting desk. Many
of them can send OSC, such as TouchOSC, QLab, Companion, QLC+ and grandMA3.

| A button can | A fader can |
|---|---|
| Start a scene or a playlist | Set the brightness of one light, or of all |
| Go to the next scene in the playlist, or stop it | |
| Turn all lights off and on | |
| Press a [color pad](../guide/color_pads.md) | |

To send LedFx's colors to another program, use the [OSC device](../devices/osc.md) instead. For a desk
that sends Art-Net, see [Lighting desk (DMX)](soundswitch_dmx.md).

## Set it up

1. In LedFx, open **Settings**, press **Add an integration** and choose **OSC control**.
2. Press **Add**. LedFx now listens on port 8000.
3. In your program, set where it sends OSC to:
   - **Address:** `127.0.0.1` if it runs on the same computer as LedFx. Otherwise, the IP address of the computer
     LedFx runs on.
   - **Port:** 8000, or the number under **Port** in LedFx.
   - **UDP or TCP:** LedFx hears both. See [your program](#your-program) for what to choose.
4. On LedFx's page, press **Add** under **What the buttons and faders do**.
5. Press the button or move the fader. Its message fills in.
6. Under **What it does**, choose what should happen, and press **Save**.

If your program sends things all the time by itself, such as a clock, LedFx lists them and waits for yours. You can
also type the message.

### A fader

Move the fader all the way down and up, and **Dark at** and **Full brightness at** fill in. LedFx expects a fader to end
at 1, 100, 127 or 255. If yours ends at another number, such as 10, type that number under **Full brightness at**.
Otherwise, the lights won't reach full brightness. If you swap the two numbers, the fader works the other way round.

### A button that stays on

**Lights off and on** and **Press a color pad** can work in two ways:

- **Each press switches:** one press turns it on, and the next turns it off.
- **Follow the button:** it's on as long as the button is. Your program has to send a 0 when you let go of the button, or
  when you switch it off.

## Your program

We tried this with QLC+. The steps for the other programs are from their makers' own pages.

### TouchOSC

Under [Connections, OSC](https://hexler.net/touchosc/manual/connections-osc), switch on a connection and set its **Type**
to **UDP**. Type the address in **Host** and the port in **Send Port**. **TCP Client** works as well, with either
**Framing**.

### QLab

In the workspace's settings, under [Network, Network Outputs](https://qlab.app/docs/v5/fundamentals/workspace-settings/#the-network-outputs-tab),
add a patch that sends OSC messages to LedFx's address and port. Then make a
[Network cue](https://qlab.app/docs/v5/networking/network-cues/) for each thing that LedFx should do, with a message that you
make up, such as `/ledfx/party`. QLab needs a license for Network cues.

### Companion

Add the connection [Generic OSC](https://bitfocus.io/connections/generic-osc). Choose **UDP** or **TCP**, but not **TCP (Raw)**:
it doesn't say where a message ends, so LedFx can't read it.

Add a message to the button's [Press actions](https://companion.free/user-guide/v4.3/config/buttons/creating/steps). In LedFx, choose
**Each press switches** for it. For **Follow the button**, send 1 in the **Press actions**, and the same message with 0 in the
**Release actions**.

### QLC+

Give a universe an output from the [OSC plugin](https://docs.qlcplus.org/v5/plugins/osc). In the plugin's settings, set
**Output address** to LedFx's address and **Output port** to the number under **Port** in LedFx. QLC+ then sends a message for each channel that changes. Channel 1
of universe 1 is `/0/dmx/0`, because the message counts both from 0.

Set a button's **Pressure behaviour** to **Flash Function**. With **Toggle Function on/off**, each second press sends a 0, and
LedFx takes that as letting go. So only use it with **Follow the button**.

### grandMA3

Open [Menu, In & Out, OSC](https://help.malighting.com/grandMA3/2.2/HTML/remote_inputs_osc.html) and switch on **Enable Output**.
In a line of the table, set **Destination IP** and **Port** to LedFx's, and **Send** to **Yes**. The desk sends the name of the
button or fader with the address, such as `/13.13.1.6.1 Flash`. LedFx takes both together as the message, so each
button of a sequence can do something else.

## If nothing happens

The box above the list shows the last message, and what it did.

| You see | What to do |
|---|---|
| **Nothing has come in yet** | Check the address and the port in your program. A firewall on LedFx's computer can also keep the messages out |
| **Nothing is set up for this message** | Press **Add this message**, and choose what it does |
| **LedFx can't receive over TCP**, or over UDP | Another program is using that port. Use the other way, or choose another port in LedFx and in your program |
| **LedFx can't read what a program sends over TCP** | The program doesn't say where a message ends. In Companion, choose **TCP**, not **TCP (Raw)** |
| **No playlist is playing** | **Next scene in the playlist** only works while a playlist is playing |

**In Docker,** the port is open if you followed [our steps](../installing.md#docker). If you list the ports yourself instead of using
`network_mode: host`, add `8000:8000/udp`, and `8000:8000/tcp` for TCP. If you chose another port in LedFx, write that
number instead of 8000.

## Who can use it

OSC has no password. Anyone on your network can send a message that you set up, and LedFx then does what you chose for
it. They can't do anything else with it: no deleting, and no changes to the settings. If only programs on LedFx's own computer should be
heard, set **Listen on** to `127.0.0.1`, under **Advanced**.

In Docker, that only works with `network_mode: host`. If you list the ports yourself, leave **Listen on** at `0.0.0.0` and
write `127.0.0.1:8000:8000/udp` in the list, and the same with `/tcp` for TCP. This needs Docker 28 or newer: with an
older one, other devices on your network can still send to LedFx. Other containers in the same Docker network always can.

## If you go back to LedFx 3.0

LedFx 3.0 has no OSC control, and removes what you set up here, so first make a copy of `config.json`.
