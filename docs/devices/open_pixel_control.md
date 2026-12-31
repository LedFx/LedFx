# Open Pixel Control

[Open Pixel Control](http://openpixelcontrol.org/) (OPC) is a simple protocol for LED controllers and for programs that
display lights, such as fcserver for Fadecandy boards and the simulator that comes with OPC. LedFx sends the frames,
and the controller or program is the server that receives them.

## Set it up

Open **Devices** in LedFx, press **Add a device** and choose **Open Pixel Control**. LedFx can't find these servers
automatically, so fill in:

- **Address**: where the server is running.
- **Number of LEDs**: how many LEDs LedFx sends colors for.
- **Port**, under **Advanced**: 7890, unless your server uses another one.
- **How LedFx sends**, under **Advanced**: TCP or UDP. Nearly every server supports TCP. Choose UDP only if yours requires it.
- **Channel**, under **Advanced**: 0 sends to every output of the server, and any other number to just that output. LedFx
  allows one device for each address and port, so it can't send to several channels on one server.

A device you added before this choice existed stays on UDP. If its lights have never worked, choose TCP.

## TCP or UDP

| | TCP | UDP |
|---|---|---|
| Servers that support it | nearly all | few |
| Most LEDs in one device | 21,845 | 21,834 |
| LedFx notices that the server is gone | yes | not always |

Some servers, such as the one that comes with OPC, accept only one TCP connection at a time. If another program is
connected, the device shows offline until that program disconnects.

## When the device shows offline

LedFx keeps trying automatically, first after a second, and then at most a minute apart. Your other lights keep
running meanwhile.

- **No answer**: nothing is accepting connections at this address and port. Check that the server is running, and
  check the port.
- **The server no longer accepts what LedFx sends**: the server has frozen, or the network is down. Once the server is working
  again, the device shows online after LedFx's next try plus up to 10 seconds, during which the server has to keep
  accepting frames.

With only a few LEDs, LedFx can take minutes to notice that a server has frozen, because the operating system holds
the few bytes back for it.
