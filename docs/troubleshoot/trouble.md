# When something doesn't work

What do you see?

- [LedFx's page doesn't open](#ledfxs-page-doesnt-open)
- [A light stays dark, or shows something else](#a-light-stays-dark-or-shows-something-else)
- [Lights stutter, freeze or lag behind](network.md)
- [Lights don't follow the music, or LedFx hears nothing](../settings/directing_audio.md#when-it-doesnt-look-right)
- [LedFx doesn't find a light](../devices/finding_devices.md#when-it-isnt-found)
- [LedFx doesn't start, or your lights and scenes are gone](#ledfx-doesnt-start-or-your-settings-are-gone)
- [An update went wrong, and you want the older LedFx back](#go-back-to-an-older-ledfx)
- [Windows blocks or removes LedFx](../installing.md#when-windows-blocks-or-removes-ledfx)
- ["This Sendspin server is too old for LedFx"](../settings/sendspin.md)

LedFx writes down what goes wrong. If its page opens, go to **Settings**, then **Log**, and choose
**Problems only**. Is your problem not here? [Report a problem](../howto/report.md) says where to
ask, and what others need to know.

## LedFx's page doesn't open

### On the computer that LedFx runs on

1. Is LedFx running? The apps for Windows and Mac show LedFx's icon beside the clock. Its menu
   has **Open**.
2. Type the whole address: <http://localhost:8888>. It begins with `http`, not `https`.
3. Does LedFx stop right after its start? Then `ledfx.log`, in
   [LedFx's folder](#where-ledfx-keeps-its-files), says why:
   - "Is LedFx already running?": a second LedFx, or something else, uses port 8888. Stop the other
     one, or start LedFx with `--port 9000` and open <http://localhost:9000>: see
     [Command line options](../launch.md).
   - "This computer doesn't let LedFx use port 8888": Windows can keep a port for itself, also when
     nothing runs there. Start LedFx with `--port 9000` too.
   - "LedFx can't listen on" an address: the computer has another one now than the one under
     **Listen on**. Start LedFx with `--host 0.0.0.0`, and change **Listen on** in the
     [settings](../settings/general.md).

### From a phone or another computer

1. Put the IP address of LedFx's computer in place of `localhost`, such as
   `http://192.168.0.50:8888`.
2. Both have to be in the same network. A guest Wi-Fi is another one.
3. Let LedFx through the firewall of its computer. Windows asks when LedFx starts for the first
   time. If you said no, Windows blocks LedFx and
   [doesn't ask again](https://learn.microsoft.com/en-us/windows/security/operating-system-security/network-security/windows-firewall/rules#applications-rules).
   Then open **Windows Security**, **Firewall & network protection**, **Allow an app through
   firewall**, and allow LedFx in private networks. Leave the firewall itself on.
   With another firewall, let TCP port 8888 in.
4. Did you change **Listen on**, in the [settings](../settings/general.md) under **Advanced**? With
   `127.0.0.1`, the page opens only on LedFx's own computer. Set it to `0.0.0.0`, press **Save**,
   and then **Restart LedFx**.
5. If LedFx runs in Docker, the container has to use the network of its host, or pass port 8888 on:
   see [Installing](../installing.md#docker).

Don't open the port to the internet. LedFx has no login: see [Security](../security.md).

## A light stays dark, or shows something else

Start with [It doesn't light up](../guide/add_a_light.md#it-doesnt-light-up). If that doesn't help:

- Is **Send to the lights** on, in the settings? With it off, LedFx sends no pictures, and the lights stay dark or show something else.
- Does no light work from a Mac? Open **System Settings**, **Privacy & Security**, **Local
  Network**, and [turn LedFx on](https://support.apple.com/guide/mac-help/mchla4f49138/mac).

### WLED

With DDP, which LedFx uses unless you change it, there is nothing to set in WLED.

| What you see | What to do |
|---|---|
| The WLED goes on with its own effect | Somebody may have pressed **Override until reboot** on WLED's page. Press the star in its top left corner |
| Only a part lights up | On WLED's page, look at the number of LEDs under **LED & Hardware**, which older versions call **LED Preferences**: LedFx takes it from there. Under **Sync Interfaces**, switch off **Use main segment only** |
| Red and green are swapped | Change **Color Order** under **LED & Hardware** |
| It is darker than on LedFx's page | WLED's own brightness counts too. WLED also dims by itself, to stay below **Maximum PSU Current**. That protects your power supply and wires: raise it only if you know what both can carry |

WLED's guide explains [these settings](https://kno.wled.ge/features/settings/).

Did you change **How LedFx sends to WLED**? DDP is best from WLED 0.13 on. The others need these
settings in WLED, under **Sync Interfaces**. A new WLED has them so:

- **UDP**: **Receive UDP realtime** is on.
- **E1.31**: the type is **E1.31 (sACN)**, **Multicast** is off, **Start universe** and **DMX start
  address** are 1, and **DMX mode** is **Multi RGB**. Restart the WLED after a change.

### ESPixelStick

Choose **DDP** as its input, and add it to LedFx as **DDP**. It
[needs no other settings](https://github.com/forkineye/ESPixelStick/wiki/Supported-Inputs-and-Outputs#ddp).

With **E1.31 (sACN)**, both sides have to split the LEDs in the same way, or the colors are wrong from
LED 171 on:

- In the ESPixelStick, set **Channels per Universe** to **510**. It is 512 unless you change it.
- In LedFx, leave **Channels in a universe** at **510**. It is in the settings of the device, under
  **Advanced**, and is enough for 170 LEDs.

Its maker says how many LEDs it can take:
[about 800 on one output](https://github.com/forkineye/ESPixelStick#readme), at 40 pictures a second.

## LedFx doesn't start, or your settings are gone

(safe-mode)=

### "LedFx couldn't read its config"

LedFx's page says this at the top, and why. LedFx then runs on default settings and saves nothing.
Your file `config.json` is still there, as it was.

If you have an export, or a [copy that LedFx made](#copies-that-ledfx-makes):

1. Open **Settings**. Under **Backup**, beside **Import**, press **Choose a file…**.
2. Choose the newest file from before the trouble. Don't take one with `DECODE` in its name: that is
   a copy of the file that LedFx can't read.
3. Press **Import**. LedFx restarts with it.

If you have none, stop LedFx, and open `config.json` in a text editor. The page names the line with
the mistake. If you can't mend it, press **Start over…** under **Backup**.

### "LedFx can't save your changes"

LedFx's page says this at the top while LedFx can't write its file `config.json`. The lights work on, but
what you change now is lost if LedFx stops. LedFx tries again every few seconds, and the message goes
away once your changes are saved.

- If the disk is full, make some room.
- If not, look in the [log](#where-ledfx-keeps-its-files) for `Failed to save config.json`: the reason
  is behind it. After `Permission denied`, allow LedFx to write in its folder.

### LedFx stops as soon as an effect starts

Start LedFx once with this option. It switches off the effects of all lights, and keeps their settings:

```console
ledfx --clear-effects
```

Then start LedFx as usual, and give the lights their effects again, one by one. Leave out the one
that stops LedFx, and [tell the developers](../howto/report.md) which it is.

[Command line options](../launch.md) says how to add an option to a shortcut.

### Start over

If the page opens, press **Start over…** under **Backup** in the settings. LedFx keeps a copy of
what you had.

If LedFx doesn't start at all:

1. Stop LedFx.
2. In [LedFx's folder](#where-ledfx-keeps-its-files), give `config.json` another name, such as
   `config-old.json`. Don't delete the folder.
3. Start LedFx. It makes a new, empty `config.json`.

If LedFx runs now, you can try the old file: import it as above. If LedFx stops again, the old file
is the reason.

### Go back to an older LedFx

An older LedFx can't use all that a newer one saves. Without these steps, some of your lights stay
dark. You lose what you changed since the update.

1. Stop LedFx, and install the older version. On Windows, to go back to 2.2.1 or older, first uninstall
   LedFx in Windows' settings, under **Apps**, or you have both. With the zip, delete its folder instead,
   unless you keep your settings in it. Otherwise your settings stay.
2. In [LedFx's folder](#where-ledfx-keeps-its-files), look for a file that starts with
   `config_backup_VERSION`. If there is none, the update didn't change the format: leave
   `config.json` as it is, and go to step 5.
3. Give `config.json` another name, to keep it.
4. Each `config_backup_VERSION` file has its day in its name. Look for the day on which you first started the
   newer version. If there is none, take the last one before it. Copy it, and name the copy `config.json`.
5. Start LedFx.

If you use Home Assistant, delete LedFx's lights there. The old LedFx adds its own again.

(quarantined-settings)=

### One setting is back at its default

If LedFx can't use a single setting, it takes the default. A light or device that it can't use at all
is left out. The old value is in `config.quarantine.jsonl`, in LedFx's folder. Each line there has one:
`path` says where it was, `value` what it was, and `errors` why LedFx didn't take it. Enter it again on
the page.

### Copies that LedFx makes

LedFx copies `config.json` before it replaces or mends the whole file. It makes no copy each day, so
press **Export…** now and then: see [Settings and backup](../settings/general.md#backup).

The copies are in LedFx's folder. Their names say why and when, such as
`config_backup_DELETE_20260929-174512.json`:

| Name | When LedFx makes it |
|---|---|
| `VERSION` | Before a newer LedFx changes the file to its own format |
| `IMPORT` | Before an import |
| `DELETE` | Before you start over |
| `QUARANTINE` | Before it takes out what it can't use |
| `DOWNGRADE` | When a newer LedFx wrote the file |
| `DECODE`, `OSERROR` | When it can't read the file |

They have your passwords in them, so keep them to yourself.

## Where LedFx keeps its files

| System | Folder | How to open it |
|---|---|---|
| Windows | `%APPDATA%\.ledfx` | Press Windows+R, type it, and press Enter |
| macOS | `~/.ledfx` | In the Finder, press Shift+Command+G, and type it |
| Linux, Raspberry Pi | `~/.ledfx` | Its name begins with a dot, so your file manager hides it. In most, Ctrl+H shows it |
| Docker | `/home/ledfx/ledfx-config` | It is in the volume that you gave the container: see [Installing](../installing.md#the-folder-with-your-settings) |

If you start LedFx with `-c`, it uses the folder that you name there.

| File | What it is |
|---|---|
| `config.json` | Everything you made: devices, lights, scenes, presets and settings, with your passwords |
| `config_backup_….json` | [Copies](#copies-that-ledfx-makes) of it |
| `ledfx.log` | What LedFx did. Older ones end in `.1` to `.5` |
| `ledfx.log.json` | The same for a [support package](../launch.md), in parts. Don't post it: it isn't cleaned |
| `assets` | [Pictures](../settings/asset_workflow.md) that you added |

On Windows, the program itself is in `%LocalAppData%\LedFx` if you used the setup. An update replaces what is
in there, so keep nothing of your own in it.

:::{warning}
Don't delete the folder to start over. Your pictures go with it, and so does LedFx itself if you installed it
with the script from `install.ledfx.app`.
:::
