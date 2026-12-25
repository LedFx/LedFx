# WebSocket client examples

New programs should use [API v2](../api_v2.md). API v1 keeps working, but it gets
nothing new.

These programs use [the websocket of API v1](../apis/websocket.md). They expect LedFx at
`localhost:8888`.

## Follow what the lights do

Python, with `aiohttp`. The program subscribes first, waits until LedFx has confirmed that, and then
reads the state, so it misses no change. When the connection ends, it starts again.

``` python
import asyncio

import aiohttp

LEDFX = "http://localhost:8888"
EVENTS = ["effect_set", "effect_cleared", "virtual_pause"]


async def follow(session):
    async with session.ws_connect(f"{LEDFX}/api/websocket") as ws:
        for number, event_type in enumerate(EVENTS, start=1):
            await ws.send_json(
                {
                    "id": number,
                    "type": "subscribe_event",
                    "event_type": event_type,
                    "ack": True,
                }
            )
        waiting = len(EVENTS)
        async for message in ws:
            data = message.json()
            if data.get("type") == "result":
                waiting -= 1
                if waiting == 0:
                    async with session.get(f"{LEDFX}/api/virtuals") as response:
                        virtuals = (await response.json())["virtuals"]
                    for virtual_id, virtual in virtuals.items():
                        print(virtual_id, virtual["effect"].get("name", "no effect"))
            elif data.get("type") == "event":
                print(data["event_type"], data["virtual_id"])
            elif data.get("success") is False:
                print("refused:", data["error"]["message"])


async def main():
    async with aiohttp.ClientSession() as session:
        while True:
            try:
                await follow(session)
            except aiohttp.ClientError as error:
                print("no connection:", error)
            await asyncio.sleep(3)


asyncio.run(main())
```

## Read the pixels of a light

Python, with `websockets`. It asks for [binary frames](../apis/websocket.md#binary-frames) of one
virtual and prints the size and the first pixel of each. Give it the id of a virtual, which
`GET /api/virtuals` lists.

``` python
import asyncio
import base64
import json
import struct
import sys

from websockets.asyncio.client import connect


async def main(virtual_id):
    async with connect("ws://localhost:8888/api/websocket") as ws:
        await ws.send(
            json.dumps(
                {
                    "id": 7,
                    "type": "subscribe_event",
                    "event_type": "visualisation_update",
                    "event_filter": {"vis_id": virtual_id},
                    "binary": True,
                }
            )
        )
        async for message in ws:
            if isinstance(message, bytes):
                rows, columns = struct.unpack_from("<HH", message, 8)
                pixels = message[12:]
            else:
                data = json.loads(message)
                if data.get("success") is False:
                    sys.exit(data["error"]["message"])
                if data.get("event_type") != "visualisation_update":
                    continue
                # From an older LedFx, with transmission_mode "compressed"
                rows, columns = data["shape"]
                pixels = base64.b64decode(data["pixels"])
            print(f"{rows} x {columns}, first pixel {tuple(pixels[:3])}")


asyncio.run(main(sys.argv[1]))
```

## Talk to other clients

JavaScript, for a browser or Node.js 22 and later. The client says who it is, prints the messages
that are [meant for it](../apis/websocket_client.md#receive-messages), and sends one to all others.
Start it twice to see both sides.

``` javascript
const ws = new WebSocket("ws://localhost:8888/api/websocket");
let myId = null;

const send = (message) => ws.send(JSON.stringify(message));

ws.onmessage = ({ data }) => {
  const message = JSON.parse(data);

  if (message.success === false) {
    console.log("refused:", message.error.message);
  } else if (message.event_type === "client_id") {
    myId = message.client_id;
    send({ id: 1, type: "subscribe_event", event_type: "client_broadcast" });
    send({ id: 2, type: "set_client_info", data: { name: "Wall", type: "display" } });
  } else if (message.event_type === "client_info_updated") {
    console.log("I am", message.name);
    send({
      id: 3,
      type: "broadcast",
      data: {
        broadcast_type: "custom",
        target: { mode: "all" },
        payload: { text: "Hello" },
      },
    });
  } else if (message.event_type === "client_broadcast") {
    if (message.target_uuids.includes(myId)) {
      console.log(message.sender_name, "says", message.payload);
    }
  }
};

ws.onclose = ({ code }) => console.log("closed with code", code);
```

The first client prints `refused: No clients matched target specification: {'mode': 'all'}`, as
nobody else is there yet.

## Send pictures to the lights

Python, with `websockets`. It sends [pictures](../apis/websocket.md#send-pictures) of a moving bar to
every virtual that runs the Frontend effect.

``` python
import asyncio
import struct

from websockets.asyncio.client import connect

ROWS, COLUMNS = 16, 16
NAME = b"moving bar"


async def main():
    header = struct.pack("<BHHB", 1, COLUMNS, ROWS, len(NAME)) + NAME + b"\0"
    async with connect("ws://localhost:8888/api/websocket") as ws:
        position = 0
        while True:
            row = bytearray(3 * COLUMNS)
            row[3 * position : 3 * position + 3] = 255, 80, 0
            await ws.send(header + bytes(row) * ROWS)
            position = (position + 1) % COLUMNS
            await asyncio.sleep(1 / 30)


asyncio.run(main())
```
