<p align="center">
  <img src="https://raw.githubusercontent.com/LedFx/LedFx/main/ledfx_assets/discord.png" alt="The LedFx logo: FX in a ring of all colors" width="140">
</p>

<h1 align="center">LedFx</h1>

<p align="center"><strong>Makes your LEDs dance to your music.</strong></p>

<p align="center">
  <a href="https://github.com/LedFx/LedFx/releases/latest"><img src="https://img.shields.io/github/v/release/LedFx/LedFx" alt="Latest release"></a>
  <a href="https://docs.ledfx.app/en/latest/"><img src="https://img.shields.io/badge/docs-docs.ledfx.app-blue" alt="Documentation"></a>
  <a href="https://discord.gg/xyyHEquZKQ"><img src="https://img.shields.io/discord/469985374052286474?label=discord" alt="Chat on Discord"></a>
</p>

LedFx is a free program for a computer in your home. It listens to your music and sends live
effects to your LED strips, panels and bulbs over the network. You control it from a browser, even on
your phone.

![Five lights on LedFx's page, each with an effect that moves with the music](https://raw.githubusercontent.com/LedFx/LedFx/main/docs/_static/guide/lights.webp)

- **Lights:** [WLED](https://kno.wled.ge/), Philips Hue, LIFX, Nanoleaf, Govee, Twinkly, OpenRGB,
  and anything that accepts Art-Net, E1.31 (sACN) or DDP. [All devices](https://docs.ledfx.app/en/latest/devices/index_devices.html)
- **Music:** whatever the computer is playing, a microphone or a cable, or a sound server such as
  Music Assistant or Snapcast. [Where is your music?](https://docs.ledfx.app/en/latest/guide/where_is_your_music.html)

## Get LedFx

| You have | Get it |
|---|---|
| **Windows** | [Download](https://github.com/LedFx/LedFx/releases/latest) the file that ends in `win-x64-setup.zip` |
| **Mac** | [Download](https://github.com/LedFx/LedFx/releases/latest) the file that ends in `osx-arm64.tar.gz`, or in `osx-intel.tar.gz` for a Mac with an Intel processor |
| **Linux** | A few packages, then one command: [Installing on Linux](https://docs.ledfx.app/en/latest/installing.html#linux-installation) |
| **Docker** | `ghcr.io/ledfx/ledfx`: [how to run it](https://docs.ledfx.app/en/latest/installing.html#docker) |

[Installing LedFx](https://docs.ledfx.app/en/latest/installing.html) covers each one step by step. Who builds the downloads, and
how the Windows ones will be signed, is in the [Code signing policy](https://docs.ledfx.app/en/latest/code-signing-policy.html).

## First steps

1. Start LedFx, and open <http://localhost:8888> in a browser on the same computer.
2. LedFx lists the lights it finds: press **Add**. If yours isn't there, press **Add a device**. No LEDs yet?
   **Try it on the screen**.
3. Press **Choose an input**: what the computer plays, a microphone or a sound server.
4. Play some music, open your light and press the picture of an effect.

[First steps](https://docs.ledfx.app/en/latest/guide/first_steps.html) continues from here.

These steps are for LedFx 3.0.0. Until it's released, the download is 2.2.1, which looks different: see
[its guide](https://docs.ledfx.app/en/v2.2.1/).

## Where to go next

- [Add a light](https://docs.ledfx.app/en/latest/guide/add_a_light.html), or make your own LED strip
- [Effects and colors](https://docs.ledfx.app/en/latest/guide/effects.html), and [scenes](https://docs.ledfx.app/en/latest/settings/scenes.html) that bring them back
- [Home Assistant](https://docs.ledfx.app/en/latest/guide/home_assistant.html)
- [When something doesn't work](https://docs.ledfx.app/en/latest/troubleshoot/trouble.html)
- [All of the documentation](https://docs.ledfx.app/en/latest/), and the [API](https://docs.ledfx.app/en/latest/api_v2.html) for your own programs

## Community

Ask, help others and show what you built on [Discord](https://discord.gg/xyyHEquZKQ). Found a bug?
[Report it](https://docs.ledfx.app/en/latest/howto/report.html).

## Contributing

Pull requests are welcome. [How to contribute](https://github.com/LedFx/LedFx/blob/main/CONTRIBUTING.md) lists the
issues that you can take, and what to do next. The
[guidelines](https://docs.ledfx.app/en/latest/contributing.html) say more about pull requests, and there's a
[development setup](https://docs.ledfx.app/en/latest/developer/developer.html). Everybody here follows the
[Code of Conduct](https://github.com/LedFx/LedFx/blob/main/CODE_OF_CONDUCT.md).

LedFx is made by [its contributors](https://github.com/LedFx/LedFx/blob/main/AUTHORS.rst).

## License

[GPL-3.0](https://github.com/LedFx/LedFx/blob/main/LICENSE.txt)
