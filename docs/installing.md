# Installation and Setup

LedFx runs on a computer with Windows, macOS or Linux, on a Raspberry Pi, in Docker, or as an app
in Home Assistant. Your lights and that computer have to be on the same network.

| You have | Go to |
|---|---|
| Windows | [The installer](#windows-installation) |
| A Mac | [The app](#macos-installation) |
| Linux | [A package or two, then one command](#linux-installation) |
| A Raspberry Pi | [The same, with two more packages](#raspberry-pi-installation) |
| A server or a NAS with Docker | [The Docker image](#docker) |
| Home Assistant OS | [The app](guide/home_assistant.md#run-ledfx-in-home-assistant) |

The official LedFx downloads are on
[github.com/LedFx/LedFx/releases](https://github.com/LedFx/LedFx/releases), which
[download.ledfx.app](https://download.ledfx.app) also leads to, and the Docker image is on GitHub as
`ghcr.io/ledfx/ledfx` and on [Docker Hub](https://hub.docker.com/r/ledfxorg/ledfx).

Once LedFx is running, follow the [first steps](guide/first_steps.md).

Want to try what isn't released yet? Download a release candidate for the next version from
[the releases](https://github.com/LedFx/LedFx/releases), if there is one. Or try the latest changes:
the `edge` [Docker image](#docker), or [LedFx's code](developer/developer.md).

## Windows Installation

1.  [Download the latest release](https://download.ledfx.app): the file that ends in
    `win-x64-setup.zip`.
2.  Unzip it, and open the installer inside. Windows may warn you about it: see
    [below](#when-windows-blocks-or-removes-ledfx).
3.  Follow the installer. On its first page, tick **Start on login** if you want LedFx to start with Windows.
    It then asks whether LedFx may send crash reports and look for new versions. If you don't choose, LedFx
    asks you on its page, unless you closed those questions there before. You can change your answers at any time
    under **Settings**, with **Crash reports** and **Check for updates**. At the end, leave the box that runs LedFx
    ticked.
4.  LedFx has no window. It runs as an icon beside the clock, which may be hidden behind the small arrow.
    Right-click it and choose **Open**: LedFx's page opens in your browser.

Later, start LedFx from the Start menu or with its icon on the desktop.

The installer installs LedFx only for you, in `%LocalAppData%\LedFx`, and doesn't need administrator rights.
Other people who use the computer run the installer themselves. To remove LedFx, uninstall it in Windows'
settings under **Apps**. Your settings are kept.

**Do you have a LedFx from before 3.0.0?** That one is installed for all users, and the installer removes it.
Windows asks for your permission once. If you say **No**, the old LedFx stays, and the new one isn't
installed. If the old one isn't in `C:\Program Files`, most of its files are left behind, and the installer tells you
which ones you can delete. When the new LedFx starts, Windows may ask about network access again. Allow it, so that
LedFx can find your lights.

Would you rather not install anything? The file that ends in `win-x64.zip` just needs to be unzipped.
Then open `LedFx.exe` in its folder.

### Update LedFx on Windows

If you let LedFx check for updates, the **Lights** page tells you when there is a newer version. You can
also press **Check for updates** under **About**. Then:

1.  Press **Update now** under **Lights** or under **About**, and again in the window that opens. Or
    right-click LedFx's icon beside the clock, and choose **Update to … now**.
2.  LedFx downloads the new version, checks that it comes from us, and restarts. Your lights are dark for
    about ten seconds.

LedFx never updates automatically. Your settings are kept, and so is **Start on login**.

- **Did you install LedFx with an installer from before 3.0.0, or does the update not work?** Download the new
  installer and run it. It replaces the LedFx that you have.
- **Using a release candidate,** such as 3.0.0rc1? It finds the next candidate too, and then 3.0.0.
- **Using the zip?** Quit LedFx, unzip the new one, and open its `LedFx.exe`. Then delete the old folder,
  unless you keep your settings in it.
- **Want the older version back?** See
  [Go back to an older LedFx](troubleshoot/trouble.md#go-back-to-an-older-ledfx).

### When Windows blocks or removes LedFx

Windows may warn you about LedFx, and Windows Defender sometimes mistakes it for malware and removes
`LedFx.exe` or another of its files. That is because our downloads
[aren't signed yet](code-signing-policy.md), so Windows doesn't know who made them. Leave your
protection on, and do this:

1. **Make sure it's ours.** Download LedFx only from the
   [releases page](https://github.com/LedFx/LedFx/releases) of this project. Delete any copy that you
   got from anywhere else. From 3.0.0 on you can also
   [check a download](code-signing-policy.md#check-a-download).
2. **"Windows protected your PC"** is only a warning about a program that Windows doesn't recognize. If
   the file is from our releases page, choose **More info** and then **Run anyway**.
3. **Did Defender remove it? Tell Microsoft it's a false alarm.** Send the zip that you
   downloaded through [Microsoft's page for that](https://www.microsoft.com/wdsi/filesubmission),
   as a **Home customer**, and say that it was detected by mistake. This helps everybody who uses
   LedFx. Sign in there so that you can see the reply later.
4. **Wait for the reply, or restore the file.** In the **Windows Security** app, open **Protection
   history**, and choose the entry about LedFx.
   - **Threat quarantined:** choose **Restore** under **Actions**. Defender then finds the file
     again and asks: **Allow on device** lets it run.
   - **Threat blocked:** the file is gone. Choose **Allow** under **Actions**, and download or
     install LedFx again.

   After that, Defender won't stop this file, even if it turns out to be harmful. So only do this with
   a file from our releases page.

You can also [install LedFx with uv](#install-with-uv). That way, you don't use the download that
Defender flags.

## macOS Installation

This is for macOS 14 or newer.

1.  [Download the latest release](https://download.ledfx.app): the file that ends in
    `osx-arm64.tar.gz` for a Mac with Apple silicon, or in `osx-intel.tar.gz` for one with an
    Intel processor.
2.  Open the file to unpack it, and move the app into your **Applications** folder.
3.  Open the app. It isn't signed by Apple yet, so at first macOS refuses to open it, and says that Apple
    could not verify it. Press **Done**, not **Move to Bin** (or **Trash**). Then open **System Settings > Privacy &
    Security**, scroll down, press **Open Anyway** beside LedFx, and confirm.
4.  From macOS 15 on, macOS asks whether LedFx may find devices on your local network: allow it, or
    LedFx can't send anything to your lights. It also asks for [access to sound](settings/directing_audio.md#macos).
5.  Open <http://localhost:8888> in your browser.

To update LedFx, quit it and do the same with the new release. When Finder asks, replace the old app.
Your settings are kept. macOS asks for access to sound again.

**Updating from LedFx 2.2.1 or older?** That app has its version in its name, such as `LedFx-2.2.1.app`,
so the new one ends up beside it. Both use the same settings. Quit the old one, and move it to the Trash. If it
was one of your login items, [add the new one](launch.md#start-ledfx-with-the-computer).

You can also [install LedFx with uv](#install-with-uv) on a Mac with Apple silicon. On a Mac with an
Intel processor, use the app: with uv, parts of LedFx would have to be compiled.

## Linux Installation

1.  Install PortAudio, which LedFx uses to get sound:

    | System | Command |
    |---|---|
    | Debian, Ubuntu | `sudo apt install curl libportaudio2` |
    | Fedora | `sudo dnf install portaudio` |
    | Arch | `sudo pacman -S portaudio` |

2.  [Install LedFx with uv](#install-with-uv).

## Raspberry Pi Installation

This is for the 64-bit Raspberry Pi OS, which runs on a Pi 3, 4, 5 and Zero 2. We've tested it on an emulated Debian
for ARM, but not yet on a real Pi. The 32-bit version [isn't supported](#with-the-32-bit-raspberry-pi-os).

1.  Install PortAudio, which LedFx uses to get sound, and a compiler for the library that drives an LED
    strip connected to the Pi's own pins:

    ``` console
    $ sudo apt install curl libportaudio2 gcc libc6-dev
    ```

2.  [Install LedFx with uv](#install-with-uv).

- **Is the music coming through a cable?** A Pi has no audio input. Plug in a USB sound card, and
  choose it on the **Audio** page. For other ways, see [Where is your music?](guide/where_is_your_music.md)
- **Is an LED strip wired to the Pi itself?** See [Raspberry Pi SPI](devices/spi_ws281x.md).

### With the 32-bit Raspberry Pi OS

LedFx doesn't support it: we don't test LedFx on it, and we don't fix problems that only happen there. Use the
64-bit version if your Pi can run it.

uv can't install LedFx on the 32-bit version, but our script may still work on Raspberry Pi OS 12 (Bookworm) or newer:

``` console
$ curl -sSL https://install.ledfx.app/ | bash
```

It installs what LedFx needs (it may ask for your password for this), and puts LedFx in `~/.ledfx`, next to
your settings. It also asks whether LedFx should start when the Pi starts. To update LedFx, run it again and
choose **Update**. We've tested it on emulated systems, but not yet on a real Pi.

## Install with uv

[uv](https://docs.astral.sh/uv/) installs programs that are written in Python. It also downloads the
right Python for LedFx, and leaves any Python that you already have alone.

1.  Install uv, then open a new terminal:

    | System | Command |
    |---|---|
    | Linux | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
    | Windows | `winget install --id=astral-sh.uv -e` |
    | Mac, with [Homebrew](https://brew.sh/) | `brew install uv` |

    uv's own page has [other ways](https://docs.astral.sh/uv/getting-started/installation/).

2.  Install LedFx:

    ``` console
    $ uv tool install --python 3.14 ledfx
    ```

    Leave `--python 3.14` in. Without it, uv may choose a Python that is too new for LedFx, or 3.11, on
    which LedFx can't get sound from Music Assistant.

3.  Start LedFx. Its page opens in your browser:

    ``` console
    $ ledfx --open-ui
    ```

    If the terminal can't find `ledfx`, run `uv tool update-shell`, and open a new terminal.

| You want to | Command |
|---|---|
| Update LedFx | `uv tool upgrade ledfx` |
| Remove LedFx, but keep your settings | `uv tool uninstall ledfx` |
| Try LedFx without installing it | `uvx --python 3.14 ledfx --open-ui` |

To make it start when the computer starts, see
[Start LedFx with the computer](launch.md#start-ledfx-with-the-computer).

This is for LedFx 3.0.0 and newer. LedFx 2.2.1 also needs a C compiler, even on Windows and a Mac:
on Debian and Ubuntu that's the package `build-essential`, on Fedora and Arch `gcc`.

If you manage Python yourself, `pip install ledfx` works too, with Python 3.12 to 3.15. With 3.11, LedFx
can't get sound from Music Assistant.

### Change from pip to uv

Your settings are kept: they're in [a separate folder](troubleshoot/trouble.md#where-ledfx-keeps-its-files).

1.  Quit LedFx. If it starts with the computer, turn that off.
2.  Remove the old LedFx. If it's in a virtual environment, delete that environment's folder. Otherwise run
    `python -m pip uninstall ledfx`.
3.  [Install LedFx with uv](#install-with-uv).

**Did you install LedFx with the script from `install.ledfx.app`?** You can stay with it: run it again and
choose **Update**. To switch to uv, run it and choose **Uninstall** instead of steps 1 and 2, and keep your
settings when it asks. Don't delete the `~/.ledfx` folder yourself, because your settings are in it.

## Docker

These steps are for Docker on Linux. The image is for Intel, AMD and 64-bit ARM processors.

1.  Create a file called `docker-compose.yml` in a new folder:

    ``` yaml
    services:
      ledfx:
        image: ghcr.io/ledfx/ledfx:latest
        container_name: ledfx
        restart: unless-stopped
        network_mode: host  # so that LedFx finds your lights
        volumes:
          - ledfx-config:/home/ledfx/ledfx-config
    volumes:
      ledfx-config:
    ```

2.  In that folder, run `docker compose up -d`.
3.  In your browser, open `http://ADDRESS:8888`, replacing `ADDRESS` with the IP address of that
    computer.

To update LedFx, run `docker compose pull`, then `docker compose up -d`.

The `latest` tag is the latest release, and `edge` has the newest changes, some of which may not be released
until a later version. A release candidate is tagged with its version, such as `3.0.0rc1`. The same image is on
[Docker Hub](https://hub.docker.com/r/ledfxorg/ledfx) as `ledfxorg/ledfx`.

Want to help test the next version? Use `rc` instead of `latest`: it's always the newest version,
including release candidates, and later the final release. First copy your settings folder, in case you
want to go back:

``` console
$ docker cp ledfx:/home/ledfx/ledfx-config ledfx-config-copy
```

**Where does the sound come from?** The easiest way is [Music Assistant or
Snapcast](guide/where_is_your_music.md#music-assistant-or-snapcast-plays-it): the sound comes over the
network, and the container needs nothing else. For other ways, see [PulseAudio](#pulseaudio).

### The folder with your settings

LedFx keeps its settings in `/home/ledfx/ledfx-config`. The volume above keeps them when the
container is removed.

Want them in a folder on your computer? LedFx runs as the user 1000:1000 in the container,
and has to be able to write there. Docker would create the folder as root, so create it yourself first:

``` console
$ mkdir -p ~/ledfx/config
$ sudo chown 1000:1000 ~/ledfx/config
```

Then replace the first `ledfx-config` under `volumes` with `~/ledfx/config`.

If the log says that LedFx can't write to `/home/ledfx/ledfx-config`, the folder or volume belongs to
another user. This gives it, and everything in it, to LedFx:

``` console
$ docker run --rm --volumes-from ledfx busybox chown -R 1000:1000 /home/ledfx/ledfx-config
$ docker start ledfx
```

If your container isn't called `ledfx`, write its name instead.

### PulseAudio

The container has a sound server of its own, PulseAudio. LedFx hears what other programs play on it.

**From an iPhone, iPad or Mac, with AirPlay.** Our
[example](https://github.com/LedFx/LedFx/blob/main/ledfx_docker/docker-compose-example.yml) starts
[shairport-sync](https://github.com/mikebrady/shairport-sync) beside LedFx. In the folder with that file,
first create the folder that the two share:

``` console
$ mkdir pulse
$ sudo chown 1000:1000 pulse
```

LedFx empties that folder when it starts, so keep nothing else there. This plays no sound itself: to hear the
music, you need another AirPlay speaker.

**From the computer that Docker runs on**, if it has PulseAudio, and your user ID there is 1000
(`id -u` shows it). Add these lines to `ledfx` in `docker-compose.yml`:

``` yaml
    environment:
      - PULSECLIENTMODE=1
    volumes:
      - ledfx-config:/home/ledfx/ledfx-config
      - /run/user/1000/pulse/native:/home/ledfx/.config/pulse/pulseaudio.socket
```

LedFx then listens to that computer's default input, and you can
[direct the sound to it](settings/directing_audio.md#linux). PulseAudio on that computer usually starts
when you log in, so start the container after that.

## Which processor

Does LedFx fail to start with the message `NumPy was built with baseline optimizations: (X86_V2) but your machine
doesn't support: (X86_V2)`? Then the processor lacks a feature that LedFx needs: on Intel and AMD, the
level x86-64-v2, with SSE4.2 and POPCNT. ARM processors aren't affected.

Often, a virtual machine hides it. In Proxmox, set the machine's processor type to `host` or
`x86-64-v2` instead of `kvm64`, then shut the machine down and start it again. A restart from inside
isn't enough.
