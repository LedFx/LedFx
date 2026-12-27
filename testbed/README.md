# Test bed

LedFx among the things it works with, in Docker, on a network that nothing gets out of. Use it to try LedFx and its UI by hand, or to run tests that ask what reached a light.

## Use

You need an x86-64 machine, Docker with Compose, and Node.js 24.2 or newer. To add or update a package you also need npm 11.10 or newer, which leaves out releases that are less than 14 days old. Run these in `testbed/`:

```sh
npm ci
npx playwright install chromium       # the tests need a browser
npm run up                            # start everything, and print the addresses
npm test                              # run the tests
npm test -- home-assistant            # only some: Playwright's own arguments work
npm run logs -- ledfx                 # what a service writes
npm run down                          # stop, and forget everything but the downloads
npm run down -- --all                 # what it built and installed too
npm run verify                        # after a change here: format, lint, types, and the wall's own tests
```

Build LedFx's web page first: `npm ci && npm run build` in `ui/`. Without it, the tests that go through the page are skipped. Most don't: they use LedFx's API, and look at what reached a light.

`npm run up -- wled` adds WLED's real firmware. Building it the first time takes several minutes. `npm run up -- soloist` adds Spotify: [see below](#spotify).

LedFx runs from this checkout, or from the one that `LEDFX_DIR` names, read-only. After a change there, run `up` again: it starts everything afresh. After a change to the wall, `docker restart ledfx-testbed-wall-1` is enough.

`down --all` leaves the images that Docker downloaded, since other projects may use them. Home Assistant's and Music Assistant's are several gigabytes: `docker image rm` removes them.

| Open                                           | At                       |
| ---------------------------------------------- | ------------------------ |
| LedFx                                          | <http://localhost:18888> |
| The pixel wall: every light, and what it shows | <http://localhost:18080> |
| Home Assistant                                 | <http://localhost:18123> |
| QLC+                                           | <http://localhost:19999> |
| Music Assistant                                | <http://localhost:18095> |

Home Assistant, Music Assistant and the broker have the same account: `testbed` with the password `only-in-here`. In LedFx's settings, use the names of the services: the broker is `mosquitto`, QLC+ is `qlcplus`, and every light of the wall is at `wall`.

## What is in it

| What LedFx talks to                                                                                                 | What runs here                                                                                     | What a test sees                                                                              |
| ------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| DDP, sACN (to one address and to everyone), Art-Net, WLED's UDP (four formats), OSC (four ways), Open Pixel Control | the wall                                                                                           | each pixel's color                                                                            |
| Nanoleaf (UDP and TCP), Govee, Twinkly, Zengge, Philips Hue                                                         | the wall, which also answers as such a device: pairing, layout, status, and Hue's encrypted stream | each pixel's color                                                                            |
| Adalight                                                                                                            | a serial port in LedFx's container that leads to the wall                                          | each pixel's color                                                                            |
| WLED, found by the search                                                                                           | the wall, which answers and announces itself as one                                                | the light in the UI, and its pixels                                                           |
| WLED, its own firmware                                                                                              | an ESP32 in Espressif's QEMU, with `up wled`                                                       | what the firmware made of LedFx's packets: it sends its pixels on to the wall                 |
| LIFX, also by its search                                                                                            | [lifx-emulator](https://github.com/Djelibeybi/lifx-emulator), a strip                              | the strip's zones                                                                             |
| OpenRGB, also by its search                                                                                         | OpenRGB 1.1, with a keyboard that it only pretends to have                                         | the keyboard's LEDs                                                                           |
| MQTT                                                                                                                | Mosquitto                                                                                          | a message starts a scene                                                                      |
| Home Assistant over MQTT                                                                                            | Home Assistant and Mosquitto                                                                       | the entities, what they do to a light, and the audio inputs                                   |
| QLC+                                                                                                                | QLC+ 5, without a screen                                                                           | its buttons and slider, and a pad that a button in it presses over Art-Net                    |
| Sendspin                                                                                                            | a small server, and a speaker for Music Assistant, with Sendspin's own library                     | LedFx hears its music                                                                         |
| Snapcast                                                                                                            | Snapcast's own server                                                                              | LedFx hears its music                                                                         |
| Music Assistant                                                                                                     | Music Assistant                                                                                    | LedFx hears it, also in a group, pauses another speaker, and starts a scene at a moment there |
| Spotify                                                                                                             | Soloist, Spotify's own speaker program, with `up soloist` and your account                         | LedFx's computer reaches it                                                                   |
| A sound card                                                                                                        | PulseAudio with a speaker that doesn't exist                                                       | LedFx hears what is played on it                                                              |

The music is made when it starts, so it isn't anybody's recording.

## What isn't in it

- **Launchpad**, MIDI and a **Raspberry Pi's pins** need hardware.
- **LIFX** bulbs, tiles and candles: one address is one device, and here it is a strip. Change the last lines of `lifx/Dockerfile` for another.
- **Nanoleaf's first panels** (Light Panels), which LedFx addresses in another way.
- **A search that finds WLED's own firmware.** The emulated network card lets no multicast in, so the firmware never hears the question. The wall answers it.
- **A lamp's own limits.** The stand-ins show any number of pixels.
- **How it looks on real LEDs**, and how long they take. Only a camera can tell. Nor is there Wi-Fi that drops packets.
- **WLED's firmware at full speed.** The emulated chip takes 60 frames a second, and it answers web requests, but both at once lock it up. The test sends 20. That is the emulation or this unmerged branch ([WLED-MM#303](https://github.com/MoonModules/WLED-MM/pull/303)): it says nothing about a real WLED.

## Spotify

[Soloist](https://developer.spotify.com/personal/documentation/soloist) is Spotify's own speaker program. It needs an account with Premium.

1. [Get a key for Soloist](https://developer.spotify.com/dashboard/soloist) from Spotify.
2. Write it in `testbed/.env`, which git leaves out, or set the variable yourself:

   ```sh
   SOLOIST_API_KEY=your key
   ```

3. Pair it with your account, once: `npm run pair`, and choose "LedFx" from the devices in your Spotify app. The app has to be on the same network as this machine. The key doesn't replace this: Soloist has no other way to log in.
4. `npm run up -- soloist`

From then on "LedFx" is a speaker in your Spotify app. What you play there comes out of the sound card that LedFx listens to, and LedFx finds Soloist at `127.0.0.1:9090`, as if it ran on the same computer.

The key and the pairing stay in a Docker volume on this machine, also after `down`. `npm run down -- --all` deletes both. Never hand on the image `ledfx-testbed/soloist`: Spotify wants everybody to get the program from them. Each version stops working 90 days after it was made. `up` gets the newest.

## Record what arrives

The wall gives every whole picture as it comes, one line of JSON each, until you hang up:

```sh
curl -N http://localhost:18080/frames        # every light
curl -N http://localhost:18080/frames/ddp    # one
```

```json
{ "light": "ddp", "atMs": 178122.41, "rgb": "/wAA/wAA" }
```

`rgb` is base64, three bytes a pixel. `atMs` is on the clock that all programs of one Linux machine share, in a container or not. Python's `time.monotonic()` reads the same one, in seconds. So the time between a sound and its light can be measured by whoever plays the sound. `e2e/frames.ts` reads recordings, and finds their rate, their longest gap and their beat.

The wall runs without Docker too, in a network of its own. Only the Hue bridge is missing then, as the Dockerfile makes its certificate:

```sh
unshare -rn sh -c 'ip link set lo up && ip route add 224.0.0.0/4 dev lo && node wall/main.ts'
```

With addresses after `wall/main.ts`, such as `127.0.0.20 127.0.0.21`, there is a WLED at each of them, so that several LedFx can run side by side. Each has its own name and MAC address, and its lights carry its address: `ddp@127.0.0.20`, `wled-udp@127.0.0.20` and `sacn@127.0.0.20`. They get no multicast. Every other light is there once, at all addresses.

Of a packet of WLED's UDP, the wall reads 1460 bytes, as WLED on an ESP32 does. What is over that stays dark.

A picture in several packets that nothing ends (WLED's DNRGB, Art-Net, sACN without a sync) is recorded when its first packet comes. The rest of it is then from the picture before.

## Break things

| To see what LedFx does when                               | Do                                                                                                                          |
| --------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------- |
| all lights lose their power                               | `docker kill ledfx-testbed-wall-1`, and `docker start` to bring them back                                                   |
| a WLED's web server refuses, while its pixels still work  | `curl -X PUT http://localhost:18080/wled/off`, and `/wled/on`                                                               |
| a WLED gets no pixels, while its web server still answers | `curl -X PUT http://localhost:18080/pixels/off`, and `/pixels/on`                                                           |
| one of several WLEDs is off                               | the same two, with `?at=127.0.0.20`                                                                                         |
| a Hue bridge asks for its button before it pairs          | `curl -X PUT http://localhost:18080/hue/locked`, then `/hue/press` to press it. `/hue/open`: everyone can pair, as at first |
| a Hue bridge was reset, and knows nobody                  | `curl -X PUT http://localhost:18080/hue/forget`                                                                             |
| a WLED is a matrix                                        | POST its 2D settings to its `/json/cfg`: `{"hw":{"led":{"matrix":{"mpc":1,"panels":[{"w":16,"h":16}]}}}}`                   |
| a WLED gets another number of LEDs                        | tell it as WLED's own settings page does, with a POST to its `/json/cfg`: see `e2e/away.spec.ts`                            |

`curl http://localhost:18080/requests` gives what the WLED's web server was asked, and when.

LedFx asks a WLED every 2 seconds here how it is. Otherwise it does so every 30.

## How it stays closed

`lan` is a network without a way out: not to this machine, nor to yours. Only `door` is on a normal network as well, and Soloist when you ask for it. `door` passes connections from `127.0.0.1` to the services, and starts none itself. Soloist plays from Spotify and passes nothing on, so LedFx can't get out through it. `npm run pair` runs Soloist alone on your own network, until it is paired. That matters because LedFx searches, broadcasts to and drives whatever it finds. Never give another service `ports` or `network_mode: host`. `door` also asks nobody outside for a service that isn't running, or your network's own `home-assistant` could answer. `isolation.spec.ts` checks all this.

## Adding a light

1. Write `wall/protocols/<name>.ts`: a function that takes a packet and calls `lights.show` and `lights.done`. Go by the maker's description, or by code that others wrote for the real thing, and link it at the top. **Never go by LedFx's code:** two sides with the same mistake agree, and the test passes.
2. Refuse what a real one refuses: a wrong length, a missing token, colors before it was told to listen.
3. Test it with bytes from that description in `wall/tests/protocols.test.ts`.
4. Listen for it in `wall/main.ts`.
5. Add it to the list in `e2e/pixels.spec.ts`.

Govee's command for single parts, Zengge, and Nanoleaf's stream have no public description by their maker. Those follow what several others found out, and each file names them. Three of LedFx's four ways to send OSC are its own, so the wall can only show that they carry each pixel.
