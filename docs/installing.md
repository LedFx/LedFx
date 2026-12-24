# Installation and Setup

LedFx runs on a computer with Windows, macOS or Linux, on a Raspberry Pi, or in Docker. Your
lights and that computer have to be on the same network.

| You have | Go to |
|---|---|
| Windows | [The setup](#windows-installation) |
| A Mac | [The app](#macos-installation) |
| Linux | [A package or two, then one command](#linux-installation) |
| A Raspberry Pi | [The same, with two packages more](#raspberry-pi-installation) |
| A server or a NAS with Docker | [The Docker image](#docker) |

The official downloads of LedFx are on
[github.com/LedFx/LedFx/releases](https://github.com/LedFx/LedFx/releases), where
[download.ledfx.app](https://download.ledfx.app) also leads, and the Docker image is on GitHub as
`ghcr.io/ledfx/ledfx` and on [Docker Hub](https://hub.docker.com/r/ledfxorg/ledfx).

When LedFx runs, take the [first steps](guide/first_steps.md).

Do you want to try what isn't released yet? Take a candidate for the next version from
[the releases](https://github.com/LedFx/LedFx/releases), if there is one. Or take what was changed last:
the [Docker image](#docker) `edge`, or [LedFx's code](developer/developer.md).

## Windows Installation

1.  [Download the latest release](https://download.ledfx.app): the file that ends in
    `win-x64-setup.zip`.
2.  Unzip it, and open the setup that is in it. Windows may warn you about it: see
    [below](#when-windows-blocks-or-removes-ledfx).
3.  Go through the setup. Tick **Start on login** if LedFx should always start with Windows, and at the
    end leave the box ticked that runs LedFx.
4.  LedFx has no window. It is an icon beside the clock, perhaps behind the small arrow there.
    Right-click it and choose **Open**: LedFx's page opens in your browser.

Later, start LedFx from the Start menu or with its icon on the desktop.

The setup installs LedFx for you, in `%LocalAppData%\LedFx`, and needs no administrator. Others who use
the computer run the setup themselves. To remove LedFx, uninstall it in Windows' settings under
**Apps**. Your settings stay then too.

**Do you have a LedFx from before 3.0.0?** That one is there for all users, and the setup removes it.
Windows asks for your permission once. If you say **No**, the old LedFx stays, and the new one isn't
installed. If the old one isn't in `C:\Program Files`, most of its files stay, and the setup says which
ones you can delete. When the new LedFx starts, Windows may ask again about the network. Allow it, so that
LedFx can find your lights.

Would you rather not install anything? The file that ends in `win-x64.zip` only has to be unzipped.
Then open `LedFx.exe` in its folder.

### Update LedFx on Windows

LedFx's page says under **Lights** when there is a newer version, if you let LedFx look for one. You can
also press **Check for updates** under **About**. Then:

1.  Press **Update…** under **Lights**, or **What’s new** under **About**, and then **Update now**. Or
    right-click LedFx's icon beside the clock, and choose **Update to …**.
2.  LedFx gets the new version, checks that it comes from us, and starts again. Your lights are dark for
    about ten seconds.

LedFx never updates by itself. Your settings stay, and so does **Start on login**.

- **A setup installed your LedFx before 3.0.0, or the update doesn't work?** Get the new setup and run it. It
  takes the place of the LedFx that you have.
- **You have a release candidate,** such as 3.0.0rc1? It finds the next one too, and then 3.0.0.
- **You use the zip?** Quit LedFx, unzip the new one, and open its `LedFx.exe`. Then delete the folder of the
  old one, unless you keep your settings in it.
- **You want the older version back?** See
  [Go back to an older LedFx](troubleshoot/trouble.md#go-back-to-an-older-ledfx).

### When Windows blocks or removes LedFx

Windows can warn about LedFx, and Windows Defender sometimes takes it for malware and removes
`LedFx.exe` or another of its files. That is because our downloads
[aren't signed yet](code-signing-policy.md), so Windows doesn't know who made them. Leave your
protection on, and do this:

1. **Make sure that it is ours.** Download LedFx only from the
   [releases page](https://github.com/LedFx/LedFx/releases) of this project. Delete a file that you
   have from anywhere else. From 3.0.0 on you can also
   [check a download](code-signing-policy.md#check-a-download).
2. **"Windows protected your PC"** is only a warning, about a program that Windows doesn't know. If
   the file is from our releases page, choose **More info** and then **Run anyway**.
3. **Did Defender remove it? Tell Microsoft that it is a false alarm.** Send the zip that you
   downloaded through [Microsoft's page for that](https://www.microsoft.com/wdsi/filesubmission),
   as a **Home customer**, and say that it was detected by mistake. This helps everybody who uses
   LedFx. Sign in there, so that you can see the answer later.
4. **Wait for the answer, or restore the file.** In the **Windows Security** app, open **Protection
   history**, and choose the entry about LedFx.
   - **Threat quarantined:** choose **Restore** under **Actions**. Defender then finds the file
     again and asks: **Allow on device** lets it run.
   - **Threat blocked:** the file is gone. Choose **Allow** under **Actions**, and download or
     install LedFx again.

   From then on Defender doesn't stop this file, also if it was bad after all. So do this only with
   a file from our releases page.

You can also [install LedFx with uv](#install-with-uv). That doesn't use the download that Defender
flags.

## macOS Installation

This is for macOS 14 or newer.

1.  [Download the latest release](https://download.ledfx.app): the file that ends in
    `osx-arm64.tar.gz` for a Mac with Apple silicon, or in `osx-intel.tar.gz` for one with an
    Intel processor.
2.  Open the file to unpack it, and move the app into your **Applications** folder.
3.  Open the app. It isn't signed by Apple yet, so macOS refuses at first, and says that Apple could not
    verify it. Press **Done**, not **Move to Bin** (or **Trash**). Then open **System Settings > Privacy &
    Security**, scroll down, press **Open Anyway** beside LedFx, and confirm.
4.  From macOS 15 on, macOS asks whether LedFx may find devices on your local network: allow it, or
    your lights get nothing. It also asks [for the sound](settings/directing_audio.md#macos).
5.  Open <http://localhost:8888> in your browser.

To update LedFx, quit it and do the same with the new release. When Finder asks, replace the old app.
Your settings stay. macOS asks for the sound again.

**From LedFx 2.2.1 or older:** that app has its version in its name, such as `LedFx-2.2.1.app`, so the
new one stands beside it. Both use the same settings. Quit the old one, and move it to the Trash. If it
was one of your login items, [add the new one](launch.md#start-ledfx-with-the-computer).

You can also [install LedFx with uv](#install-with-uv) on a Mac with Apple silicon. On one with an
Intel processor, take the app: with uv, parts of LedFx would have to be compiled.

## Linux Installation

1.  Install PortAudio, which brings LedFx the sound:

    | System | Command |
    |---|---|
    | Debian, Ubuntu | `sudo apt install curl libportaudio2` |
    | Fedora | `sudo dnf install portaudio` |
    | Arch | `sudo pacman -S portaudio` |

2.  [Install LedFx with uv](#install-with-uv).

## Raspberry Pi Installation

This is for the 64-bit Raspberry Pi OS, which runs on a Pi 3, 4, 5 and Zero 2. We tried it on an emulated Debian
for ARM, not yet on a real Pi. The 32-bit one [isn't supported](#with-the-32-bit-raspberry-pi-os).

1.  Install PortAudio, which brings LedFx the sound, and a compiler for the library that drives an LED
    strip on the Pi's own pins:

    ``` console
    $ sudo apt install curl libportaudio2 gcc libc6-dev
    ```

2.  [Install LedFx with uv](#install-with-uv).

- **The music comes through a cable?** A Pi has no input for sound. Plug in a USB sound card, and
  choose it on the **Audio** page. For other ways, see [Where is your music?](guide/where_is_your_music.md)
- **An LED strip is wired to the Pi itself?** See [Raspberry Pi SPI](devices/spi_ws281x.md).

### With the 32-bit Raspberry Pi OS

LedFx doesn't support it: we don't test LedFx there, and don't fix problems that only happen there. Take the
64-bit one if your Pi can run it.

uv can't install LedFx on the 32-bit one. Our script may still work, on Raspberry Pi OS 12 (Bookworm) or newer:

``` console
$ curl -sSL https://install.ledfx.app/ | bash
```

It installs what LedFx needs, for which it may ask for your password, and puts LedFx into `~/.ledfx`, beside
your settings. It also asks whether LedFx should start with the Pi. To update LedFx, run it again and choose
**Update**. We tried it on emulated systems, not yet on a real Pi.

## Install with uv

[uv](https://docs.astral.sh/uv/) installs programs that are written in Python. It gets the right
Python for LedFx too, and doesn't change one that you have.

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

    Leave `--python 3.14` in. Without it, uv may take a Python that is too new for LedFx, or 3.11, with
    which LedFx can't get the sound from Music Assistant.

3.  Start LedFx. Its page opens in your browser:

    ``` console
    $ ledfx --open-ui
    ```

    If the terminal doesn't find `ledfx`, run `uv tool update-shell`, and open a new terminal.

| You want to | Command |
|---|---|
| Update LedFx | `uv tool upgrade ledfx` |
| Remove LedFx. Your settings stay | `uv tool uninstall ledfx` |
| Try LedFx without installing it | `uvx --python 3.14 ledfx --open-ui` |

To have it start with the computer, see
[Start LedFx with the computer](launch.md#start-ledfx-with-the-computer).

This is for LedFx 3.0.0 and newer. LedFx 2.2.1 needs a C compiler as well, also on Windows and a Mac:
on Debian and Ubuntu that is the package `build-essential`, on Fedora and Arch `gcc`.

If you manage Python yourself, `pip install ledfx` works too, with Python 3.12 to 3.15. With 3.11, LedFx
can't get the sound from Music Assistant.

### Change from pip to uv

Your settings stay: they are in [a folder of their own](troubleshoot/trouble.md#where-ledfx-keeps-its-files).

1.  Quit LedFx. If it starts with the computer, turn that off.
2.  Remove the old LedFx. If it is in a virtual environment, delete the folder of that. Otherwise run
    `python -m pip uninstall ledfx`.
3.  [Install LedFx with uv](#install-with-uv).

**Did you install LedFx with the script from `install.ledfx.app`?** You can stay with it: run it again and
choose **Update**. To change to uv, run it and choose **Uninstall** in place of steps 1 and 2, and keep your
settings when it asks. Don't delete the folder `~/.ledfx` yourself, as your settings are in it.

## Docker

These steps are for Docker on Linux. The image is for Intel, AMD and 64-bit ARM processors.

1.  Make a file `docker-compose.yml` in a new folder:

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
3.  In your browser, open `http://ADDRESS:8888`, with the IP address of that computer in place of
    `ADDRESS`.

To update LedFx, run `docker compose pull`, then `docker compose up -d`.

The tag `latest` is the newest release, and `edge` has the newest changes, which may come only with a later
version. A candidate has its version as the tag, such as `3.0.0rc1`. The same image is on
[Docker Hub](https://hub.docker.com/r/ledfxorg/ledfx) as `ledfxorg/ledfx`.

Do you want to help test the next version? Write `rc` in place of `latest`: that is always the newest
version, candidates too, and later the finished one. First copy the folder with your settings, in case you
want to go back:

``` console
$ docker cp ledfx:/home/ledfx/ledfx-config ledfx-config-copy
```

**Where does the sound come from?** Easiest is [Music Assistant or
Snapcast](guide/where_is_your_music.md#music-assistant-or-snapcast-plays-it): it comes through the
network, and the container needs nothing more. For other ways, see [PulseAudio](#pulseaudio).

### The folder with your settings

LedFx keeps its settings in `/home/ledfx/ledfx-config`. The volume above lets them outlive the
container.

Do you want them in a folder of your computer? LedFx runs as the user 1000:1000 in the container,
and has to be able to write there. Docker would make the folder as root, so make it yourself first:

``` console
$ mkdir -p ~/ledfx/config
$ sudo chown 1000:1000 ~/ledfx/config
```

Then write `~/ledfx/config` in place of the first `ledfx-config` under `volumes`.

If the log says that LedFx can't write to `/home/ledfx/ledfx-config`, the folder or volume belongs to
another user. This gives it, and all that is in it, to LedFx:

``` console
$ docker run --rm --volumes-from ledfx busybox chown -R 1000:1000 /home/ledfx/ledfx-config
$ docker start ledfx
```

If your container isn't called `ledfx`, write its name instead.

### PulseAudio

The container has a sound server of its own, PulseAudio. LedFx hears what other programs play on it.

**From an iPhone, iPad or Mac, with AirPlay.** Our
[example](https://github.com/LedFx/LedFx/blob/main/ledfx_docker/docker-compose-example.yml) starts
[shairport-sync](https://github.com/mikebrady/shairport-sync) beside LedFx. In the folder of the file,
first make the one that the two share:

``` console
$ mkdir pulse
$ sudo chown 1000:1000 pulse
```

LedFx empties that folder when it starts, so keep nothing else there. This makes no sound: for that,
you need one more AirPlay speaker.

**From the computer that Docker runs on**, if it has PulseAudio, and your user there has the number 1000
(`id -u` tells you). Give `ledfx` these lines in `docker-compose.yml`:

``` yaml
    environment:
      - PULSECLIENTMODE=1
    volumes:
      - ledfx-config:/home/ledfx/ledfx-config
      - /run/user/1000/pulse/native:/home/ledfx/.config/pulse/pulseaudio.socket
```

LedFx then listens to that computer's default input, and you can
[direct the sound to it](settings/directing_audio.md#linux). Its PulseAudio usually starts when you log
in: start the container after that.

## Home Assistant

LedFx is also an app (add-on) of Home Assistant OS:
[LedFx as an app of Home Assistant](guide/home_assistant.md#ledfx-as-an-app-of-home-assistant).

## Which processor

Does LedFx not start, and say `NumPy was built with baseline optimizations: (X86_V2) but your machine
doesn't support: (X86_V2)`? Then the processor lacks something that LedFx needs: on Intel and AMD, the
level x86-64-v2, with SSE4.2 and POPCNT. ARM processors aren't affected.

Often it is a virtual machine that hides it. In Proxmox, set the machine's processor type to `host` or
`x86-64-v2` instead of `kvm64`, then shut the machine down and start it again. A restart from inside
isn't enough.
