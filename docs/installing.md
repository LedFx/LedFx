# Installation and Setup

LedFx runs on a computer with Windows, macOS or Linux, on a Raspberry Pi, or in Docker. Your
lights and that computer have to be on the same network. For the lights themselves, see
[Add a light](guide/add_a_light.md).

Where you install LedFx with `pip`, you need Python 3.11, 3.12, 3.13 or 3.14. It doesn't work with an
older or a newer one.

Do you want to try what isn't released yet? Take the [Docker image](#docker) `edge`, or
[run LedFx from its code](developer/developer.md).

## Which processor

An Intel or AMD computer needs a processor of the level x86-64-v2, which has SSE4.2, POPCNT
and a few more. Intel's have it since about 2009, AMD's since about 2011. Computers with ARM, such as a Raspberry Pi or
a Mac with Apple silicon, aren't affected.

A virtual machine can hide it. In Proxmox, set the machine's processor type to `host` or
`x86-64-v2` instead of `kvm64`, then shut the machine down and start it again. A
restart from inside isn't enough.

Without it LedFx doesn't start, and the terminal, or the container's log, says `NumPy was
built with baseline optimizations: (X86_V2) but your machine doesn't support: (X86_V2)`.

## Windows Installation

To get started on Windows the easiest option is to [download the latest
release](https://download.ledfx.app). Who builds it, and how it will be signed, is in our
[Code signing policy](code-signing-policy.md).

Each release has two downloads for Windows, with its version in their names:

-   `LedFx-…-win-x64-setup.zip` has a setup, which installs LedFx and an uninstaller.
-   `LedFx-…-win-x64.zip` is portable: unzip it, and open the folder that has LedFx.exe.

Launch LedFx with the `--open-ui` option to launch the back end and automatically open the front end in the browser. Open a terminal in the folder that has LedFx.exe first: for the setup that is `C:\Program Files\LedFx`, unless you chose another.

``` console
$ .\LedFx.exe --open-ui
```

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

From 3.0.0 on you can also install LedFx with Python, which needs no `LedFx.exe`. Take
[Python 3.12](https://www.python.org/downloads/windows/): with a newer one, Windows needs a C++
compiler for one of LedFx's parts. Then, in a terminal:

``` console
$ py -3.12 -m venv ledfx-venv
$ .\ledfx-venv\Scripts\python -m pip install ledfx
$ .\ledfx-venv\Scripts\python -m ledfx --open-ui
```

## Linux Installation

To install on Linux first ensure you have Python 3.11 through 3.14 installed, and the
library PortAudio. On Debian and Ubuntu that is `sudo apt install libportaudio2`.

1.  Install LedFx and all the dependencies using pip:

    ``` console
    $ python -m pip install ledfx
    ```

    If it says `externally-managed-environment`, make a [python
    venv](https://docs.python.org/3/tutorial/venv.html) first, and install LedFx in that:

    ``` console
    $ python3 -m venv ~/ledfx-venv
    $ source ~/ledfx-venv/bin/activate
    $ python -m pip install ledfx
    ```

2.  Run LedFx!

    ``` console
    $ ledfx
    ```

## macOS Installation

The easiest way is the app, for macOS 14 or newer:

1.  [Download the latest release](https://download.ledfx.app): the file that ends in
    `osx-arm64.tar.gz` for a Mac with Apple silicon, or in `osx-intel.tar.gz` for one with an
    Intel processor.
2.  Open the file to unpack it, and move the app into your **Applications** folder.
3.  Open the app. Apple hasn't checked it, so macOS may refuse at first. Then open **System
    Settings > Privacy & Security**, and press **Open Anyway** beside its name.
4.  Open <http://localhost:8888> in your browser.

The rest of this section, and the next one, are for those who want to install LedFx with Python
instead.

To install on macOS first ensure you have Python 3.11 through 3.14 installed.

1.  Install LedFx and all the dependencies using
    [homebrew](https://docs.brew.sh/Installation) and pip:

    ``` console
    $ brew install portaudio
    $ python3 -m pip install ledfx
    ```

2.  Alternatively, install LedFx in a [python
    venv](https://docs.python.org/3/tutorial/venv.html):

    ``` console
    $ python3 -m venv ~/ledfx-venv
    $ source ~/ledfx-venv/bin/activate
    $ python -m pip install -U pip setuptools wheel
    $ python -m pip install ledfx
    ```

3.  Launch LedFx with the `--open-ui` option to launch the back end and automatically open the front end in the browser:

    ``` console
    $ ledfx --open-ui
    ```

## macOS Installation (Apple Silicon)

To install on macOS (Apple Silicon) first ensure you have Python 3.11 through
3.14 installed.

1.  Install LedFx and all the dependencies using
    [homebrew](https://docs.brew.sh/Installation) in a [python
    venv](https://docs.python.org/3/tutorial/venv.html):

    ``` console
    $ brew install python@3.12
    $ brew install portaudio --HEAD
    $ brew install virtualenv
    $ virtualenv -p python3.12 ~/ledfx-venv
    $ source ~/ledfx-venv/bin/activate
    $ export CFLAGS="-Wno-incompatible-function-pointer-types"
    $ pip install numpy>=2.0.0 --no-cache-dir
    $ pip install "aubio-ledfx>=1.0.0" --no-cache-dir
    $ pip install --force-reinstall ledfx
    $ ledfx --open-ui
    ```

2.  If you get a numpy/aubio-ledfx error please do the following:

    ``` console
    $ pip uninstall numpy aubio-ledfx
    $ pip install numpy>=2.0.0 --no-cache-dir
    $ pip install "aubio-ledfx>=1.0.0" --no-cache-dir
    ```

3.  Launch LedFx with the `--open-ui` option to launch the back end and automatically open the front end in the browser:

    ``` console
    $ source ~/ledfx-venv/bin/activate
    $ ledfx --open-ui
    ```

## Raspberry Pi Installation

<!-- Warning Box -->
<div style="border: 2px solid red; padding: 10px; background-color: #f8d7da; color: #721c24; border-radius: 5px;">
  <strong>Warning!</strong> This installation method is still in development. Use at your
discretion.
</div>
<br>
<!-- Note Box -->
<div style="border: 2px solid blue; padding: 10px; background-color: #d1ecf1; color: #0c5460; border-radius: 5px;">
  <strong>Note:</strong> To use LedFx on a pi you will need a USB audio card, or a loopback device (software, eg [aloop](https://www.alsa-project.org/wiki/Matrix:Module-aloop))
</div>
<br>
Verify you have Python 3.11 through 3.14 by running `python3 --version`

**1.** Modify /usr/share/alsa/alsa.conf:

We need to change the default audio card from the built-in hardware on
the pi to the USB audio card in use.

``` console
$ sudo nano /usr/share/alsa/alsa.conf
```

Look for the following lines and change them accordingly:

FROM:

``` shell
defaults.ctl.card 0
defaults.pcm.card 0
```

TO:

``` shell
defaults.ctl.card 1
defaults.pcm.card 1
```

**2.** Install LedFx and all the dependencies using our [LedFx Bash
Install Script](https://install.ledfx.app):

``` console
$ curl -sSL https://install.ledfx.app/ | bash
```

To drive an LED strip wired to the Pi itself, see
[Raspberry Pi SPI Device](devices/spi_ws281x.md).

## Docker

LedFx can be run in a Docker container with some limitations – graphical entity-based features such as **Clone** will not work.

Prebuilt multi-architecture images are published to:
- **GitHub Container Registry (GHCR)**: [ghcr.io/ledfx/ledfx](https://ghcr.io/ledfx/ledfx)
- **Docker Hub**: [hub.docker.com/r/ledfxorg/ledfx](https://hub.docker.com/r/ledfxorg/ledfx)

Example pull commands:

```bash
# From GHCR
docker pull ghcr.io/ledfx/ledfx:latest

# From Docker Hub
docker pull ledfxorg/ledfx:latest
```

Tags:
- `latest` – most recent stable release
- `edge` – development build from the `main` branch

### The folder with your settings

LedFx keeps its settings in `/home/ledfx/ledfx-config`. Put a volume there, as in the
samples below, so that they outlive the container.

In the container LedFx runs as the user 1000:1000, and that user has to be able to
write to the folder. A new volume is right by itself. A folder of your computer is not
when root made it, and Docker makes one as root when it isn't there yet. So make it
first:

```bash
mkdir -p ~/ledfx/config
sudo chown 1000:1000 ~/ledfx/config
```

If the log says that LedFx can't write to `/home/ledfx/ledfx-config`, the folder or
volume belongs to another user, for example because another image used it before. Give
it to LedFx, and start the container again. If your container isn't called `ledfx`,
write its name instead:

```bash
docker run --rm --volumes-from ledfx busybox chown -R 1000:1000 /home/ledfx/ledfx-config
docker start ledfx
```

### Pulseaudio

There are two modes of running LedFx container with different behaviours of pulseaudio.

In pulseaudio server mode, pulseaudio is run as ledfx user and exposes pulseaudio socket at $HOME/.config/pulse/pulseaudio.socket.

This socket can be shared to other applications which support pulseaudio, such as [shairport-sync](https://github.com/mikebrady/shairport-sync), or such players.

The following guideline has been tailored to linux docker-compose or portainer stack.

### LedFx container in pulseaudio server mode

1. Create a folder "pulse" as your primary user with UID:GID=1000:1000

    ``` console
    $ mkdir -p ~/ledfx/pulse
    $ sudo chown 1000:1000 ~/ledfx/pulse
    ```

2. Docker-compose sample below should get LedFx running with pulseaudio socket in the folder ~/ledfx/pulse.

    ``` yaml
    volumes:
      ledfx-config:
    services:
      ledfx:
        image: ghcr.io/ledfx/ledfx:latest
        container_name: ledfx
        restart: on-failure:3
        network_mode: host
        command: ["--offline", "--clear-effects"] #optional command line arguments passed to LedFx
        volumes:
        - ledfx-config:/home/ledfx/ledfx-config:rw # Path to LedFx configuration files
        - $HOME/ledfx/pulse:/home/ledfx/.config/pulse:rw # Necessary when running in pulseaudio server mode. /path/to/ledfx/pulse should be with read write access for UID:GID=1000:1000
    ```

3. The below code can be appended to enable shairport-sync to play audio into LedFx container.

    ``` yaml
      shairportforledfx:
        image: mikebrady/shairport-sync:latest
        container_name: shairportforledfx
        restart: on-failure:3
        command: -o pa #Use this only if you do not provide a custom shairport-sync.conf file with pulseaudio backend.
        depends_on:
        ledfx:
          condition: service_healthy #so that the pulseaudio socket is available before being mounted here
        environment:
        - PULSE_SERVER="unix:/tmp/pulseaudio.socket" # Path for PulseAudio socket
        - PULSE_COOKIE="/tmp/cookie" # Path for PulseAudio cookie
        volumes:
        #- /path/to/shairportforledfx/shairport-sync.conf:/etc/shairport-sync.conf # Customised Shairport Sync configuration file. Ensure pulseaudio backend is selected. Suggested to set the ignore_volume_control to "yes" in general settings in shairport-sync.conf
        - /path/to/ledfx/pulse:/tmp # PulseAudio socket when using that backend
        logging:
        options:
          max-size: "200k"
          max-file: "10"
        network_mode: host
    ```

4. The following can be appended to run another shairport-sync to play audio to audio hardware.

    ``` yaml
      shairportaudio:
        image: mikebrady/shairport-sync:latest
        container_name: shairportaudio
        restart: unless-stopped
        devices:
        - "/dev/snd"
        volumes:
        - $HOME/shairportaudio/shairport-sync.conf:/etc/shairport-sync.conf # Customised Shairport Sync configuration file.
        logging:
        options:
          max-size: "200k"
          max-file: "10"
        networks:
        spsnet:
          ipv4_address: 192.168.1.234

    networks:
      spsnet:
        name: spsnet
        driver: macvlan
        driver_opts:
        # this is the hardware network interface of the docker host (ifconfig)
        parent: eth0
        ipam:
        config:
          # this is the subnet on which the docker host resides
          # set in a range outside of the primary DHCP server
          - subnet: 192.168.1.0/24
            gateway: 192.168.1.2 # this is the IP address of the docker host
            #use ip range 232 to 239 when using /29 as CIDR
    ```

5. A complete [docker-compose.yml](https://github.com/LedFx/LedFx/blob/main/ledfx_docker/docker-compose-example.yml) is available for a quick start.

### LedFx container in pulseaudio client mode

In LedFx pulseaudio client mode, LedFx container latches on to host's pulseaudio socket for audio input. Ensure the default recording input device is selected using pavucontrol or similar [pulseaudio command](https://wiki.archlinux.org/title/PulseAudio/Examples#Set_default_input_source) before starting the container. An assumption is that the default user is set to autologin in a headless setup, without which pulseaudio will not be running. This can cause issues when restarting the system, since docker containers usually start without a user login. Restart/recreate the container in that situation after logging in.

1. Docker-compose sample below should get LedFx running in pulseaudio client mode.

    ``` yaml
    volumes:
      ledfx-config:
    services:
      ledfx:
        image: ghcr.io/ledfx/ledfx:latest
        container_name: ledfx
        restart: on-failure:3
        network_mode: host
        command: ["--offline", "--clear-effects"] #optional command line arguments passed to LedFx
        environment:
          - PULSECLIENTMODE=1 # Set to anything to use the PulseAudio client mode Ensure correct default source is set in host pulseaudio Eg using pactl set-default-source
        volumes:
        - ledfx-config:/home/ledfx/ledfx-config:rw # Path to LedFx configuration files
        - /run/user/1000/pulse/native:/home/ledfx/.config/pulse/pulseaudio.socket # Necessary when running in pulseaudio client mode, to access host's PulseAudio socket
        - $HOME/.config/pulse/cookie:/home/ledfx/.config/pulse/cookie:ro # Necessary when running in pulseaudio client mode, to access host's PulseAudio cookie
    ```

## Device Firmware

LedFx sends to a controller with a firmware such as one of these. Then
[add it as a light](guide/add_a_light.md).

- [WLED](https://github.com/wled/WLED), for ESP32 and ESP8266: the one most people use
- [ESPixelStick](https://github.com/forkineye/ESPixelStick), for ESP8266 and ESP32
