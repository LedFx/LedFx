# Open Pixel Control Device

[Open Pixel Control](http://openpixelcontrol.org/) (OPC) is a simple protocol for LED controllers and for programs that
show lights, such as fcserver for Fadecandy boards and the simulator that comes with OPC. LedFx sends the frames, and
the controller or the program is the server that takes them.

## Set it up

Open **Devices** in LedFx, press **Add a device** and choose **Open Pixel Control**. LedFx can't find such servers by
itself, so fill in:

- **Address**: where the server runs.
- **Number of LEDs**: how many LEDs LedFx sends colors for.
- **How LedFx sends**: TCP or UDP. Nearly every server takes TCP. Choose UDP only if yours asks for it.
- **Port**, under **Advanced**: 7890, unless your server uses another one.
- **Channel**, under **Advanced**: 0 goes to every output of the server, another number to one of them. LedFx takes one device for each
  address and port, so it can't send to several channels of a server.

A device that you added before there was a choice stays on UDP. If its lights never worked, choose TCP.

## TCP or UDP

| | TCP | UDP |
|---|---|---|
| Servers that take it | nearly all | few |
| Most LEDs in one device | 21,845 | 21,834 |
| LedFx notices that the server is gone | yes | not always |

Some servers, such as the one that comes with OPC, take one TCP connection at a time. If another program is connected,
the device shows offline until that program lets go.

## When the device shows offline

LedFx keeps trying by itself, at first after a second and at most a minute apart. Other lights go on meanwhile.

- **No answer**: nothing takes connections at this address and port. Check that the server runs, and the port.
- **The server no longer takes what LedFx sends**: it hangs, or the network is gone. Once the server goes on, the device
  shows online after LedFx's next try and up to 10 seconds more, in which the server has to keep taking frames.

With only a few LEDs, LedFx can take minutes to notice that a server hangs, as the system keeps the few bytes for it.
