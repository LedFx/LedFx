# Misc Troubleshooting

## Windows blocks or removes LedFx

Is `LedFx.exe` gone, or does Windows Defender call it malware? Leave your protection on, and see
[When Windows blocks or removes LedFx](../installing.md#when-windows-blocks-or-removes-ledfx).

## Firmware Issues

### WLED

> -   Sending data, WLED going into E1.31 mode but lights not working?
>     -   Try turning off multicast and setting the start universe to 1.
> -   As long as the universe size is set to 510 LedFx should output to
>     all pixels. Maybe something in the code is not working past 1
>     universe as 1 universe is 170 LEDs
> -   Make sure \"disable WiFi sleep\" is ticked in WiFi Settings on the
>     WLED web interface.
> -   How many devices do you have?
>     -   Try 1 WLED device to start and work your way up to see where
>         the problem lies, whilst monitoring your computer performance
>         usage.
> -   Determine if it's a networking problem: Try pinging the device -
>     any large variances in ping will cause issues - LedFx is extremely
>     latency sensitive. Command prompt ping the IP address of the WLED
>     device. For example: ping 192.168.1.101

### ESPixelStick

The ESPixelStick firmware is extremely streamlined and by far the lowest
latency option.

ESPixelStick will drive all LEDs via the RX pin (like any real pixel
pusher FW should do) and will let you have thousands of LEDs in any
pixel order you want. The problem with the code is, it can\'t handle
more than a single universe, which limits you to 170 pixels. More
advanced FW will consume input spanning multiple universes.

## LedFx Configuration File

Did you try host: 0.0.0.0 or host: your-ipv4 (i.e.: 192.168.1.10)? The
127 is your localhost internal network and running anything on that
subnet will only be available from that device. Putting it on 0.0.0.0 or
your host\'s LAN IP opens up the port, 8888 in our case, to other
devices on your LAN from your host\'s IP.

## Ledfx Configuration File Corruption Recovery

If you are concerned that your ledfx config.json is corrupted.

Everything was working and you changed an effect setting or similar, and
now things no longer work, even if you restart / reboot / reinstall, it
is likely that the config.json has persisted a configuration that is
triggering a bug and causeing a crash from startup.

We will be very interested in a copy of your config.json file, please
share in discord with context.

There are two methods which can be used to attempt recovery

### Clear all active effects

Launch ledfx and clear all active effects from config.json

> ``` console
> ledfx --clear-effects
> ```

If the issue is a poisoned configuration of a specific effect, using this
launch option all active effects are cleared leaving all virtuals and
other configurations untouched.

The effect configuration will still be present in your config, and if
the specific effect is re-enabled, the crash will likely express again.

However with this method, you can recover and continue using LedFx with
the other effects, and all your existing configuration.

You can also isolate which effect is poisoned by re-enabling them one by
one, until the crash expresses.

Then pass your config.json to the LedFx team for further investigation
via #help_and_support on Discord.

### Backup and create clean config

Launch LedFx, backup and then create a clean config.json

> ``` console
> ledfx --clear-config
> ```

This nuclear option will first backup, then completely clear your
existing config.json, resolving any possible config poisoning.

Note the backup json file will be named according to the following
format

config_backup_<REASON>_<YYYYmmdd-HHMMSS>.json

for example `config_backup_DELETE_20260929-174512.json`. A `_1`, `_2`
suffix is added if two backups land in the same second. LedFx also
makes backups on its own; the reason says why:

-   `DECODE`: config.json was not valid JSON.
-   `OSERROR`: config.json could not be read.
-   `VERSION`: config.json was upgraded to a newer format.
-   `DOWNGRADE`: config.json was written by a newer LedFx.
-   `QUARANTINE`: invalid entries were removed from config.json.
-   `IMPORT`: config.json was replaced by an imported config.
-   `DELETE`: config.json was reset to defaults.

To go back to an older LedFx after an update, stop LedFx and keep a copy of
config.json: the backup doesn't have what you changed since the update. Then copy
the `VERSION` backup over config.json. Without that, lights with an effect that
got another name since, such as Single Color, stay dark, and a QLC+
integration has lost its event listeners. If you use Home Assistant, also
delete LedFx's lights there: otherwise each is there twice, and the old entity
ids belong to the ones that no longer answer.

LedFx makes no second copy while config.json stays the same, so a file it
cannot load is backed up once and not at every start.

It will be in the .ledfx directory along with the ledfx.log instances

### Safe mode

If config.json cannot be read, is not valid JSON, is not a LedFx config
or cannot be upgraded, LedFx leaves the file untouched, starts on
default settings and does not save any changes. It also stops saving
(but keeps your settings) if it could not make a backup before changing
the file. The reason is logged as an error and shown as
`config_error` in `/api/info` (it is `null` when everything is fine).
LedFx saves again after you import a config or start over, under
**Backup** in the settings. To recover, fix or replace config.json with LedFx
stopped, or import one of the backups.

### Quarantined settings

A single invalid value, such as a device without a type or an out of
range effect setting, does not stop LedFx. The value is replaced by its
default (or the entry is dropped), and the original is appended to
`config.quarantine.jsonl` in the .ledfx directory, one JSON record per
line:

> ``` text
> {"time": "...", "path": "devices.1", "value": {...}, "errors": ["..."]}
> ```

`path` says where the value was and `errors` says why it was rejected.
To get a value back, copy `value` from the record, correct it, and
re-enter it in the UI, or put it back at `path` in config.json while
LedFx is stopped.

Please note: This is a dotfile naming convention and may be hidden by
default in your file manager.

.ledfx directory will be located in a number of possible locations
according to OS.

Examples of being, but not limited to, the following locations

Windows:

> ``` console
> C:\Users\username\AppData\Roaming\.ledfx
> %appdata%\.ledfx
> ```

Linux:

> ``` console
> /home/username/.ledfx
> ~/.ledfx
> ```

MacOS:

> ``` console
> /Users/username/.ledfx
> ~/.ledfx
> ```

## Speaker Sound

My solution to this exact problem is ChromeCast audios, I have two in a
group and ChromeCast to the group. One of them is connected to my DAC
that is then connected to my amplifiers, and another is connected to a
line in on my computer in a separate room that LedFx is running on.

They\'re perfectly synchronized, but if you need to, you can do a delay
on any of the ChromeCasts within the group to adjust sync.

### Windows:

For setting up \"Stereo Mix\" recording device , please see
<https://thegeekpage.com/stereo-mix/>

If \"Stereo Mix\" is not picking up any sound, your \"Playback\" device
is probably digital (e.g.: HDMI) and external tool must be used. See the
\"Directing Audio\" documentation page.

### Squeezebox Server - Logitech

MultiRoom: <https://www.picoreplayer.org/>

### VBAN audio sync

Using Voicemeeter use VBAN, also allows mobile phone app to play your
audio. Needs a little tinkering between multi speaker devices for ms
delay. Make sure you have static IP addresses for your device and it
does support up to 4 outgoing devices streams.

Alternatively:
<https://www.audioanimals.co.uk/news/reviews/v-player-2-review-free-standalone-vst-host>

## Audio Levels

Use Vumeter to check raw audio input levels

See the [Dummy Vumeter How-To](../howto/dummy_vumeter.md) for more details.

## Frequency Response

Use a equalizer2d effect on a dummy matrix to investigate frequency response

See the [Dummy Matrix How-To](../howto/dummy_matrix.md) for more details.

Search on youtube or similar for a frequency sweep audio test.

## Sendspin / Music Assistant Compatibility

For version compatibility and Music Assistant setup guidance, see:

- [Sendspin settings compatibility notes](../settings/sendspin.md)

If LedFx says that the Sendspin server is too old, update Music Assistant to
version 2.11 or newer.

## Need more help?

Reach out to the LedFx team through Discord. Preferably copy and paste
with your answers below

> -   New build/recent upgrades?
> -   python version?
> -   LedFx version you are using?
> -   restarted your PC and issue continues?
> -   any changes/deleted your LedFx config file?
> -   Problem:
