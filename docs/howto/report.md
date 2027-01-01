# Report a problem

If you aren't sure what's wrong, ask in the **#help_and_support** channel on
[Discord](https://discord.gg/xyyHEquZKQ). Start your own post there, so that others with the same
problem can find it.

If you've found a bug in LedFx, open **Settings**, then **About**, and press **Report a problem**. A
form opens on GitHub, where you need an account. It asks for the details below, and already has the
LedFx version, the operating system and how you installed LedFx filled in. If LedFx doesn't start, [open the
form yourself](https://github.com/LedFx/LedFx/issues/new?template=bug_report.yml).

:::{warning}
Scammers reply to reports too, and they sound helpful. Never run a command that a stranger posts, whatever it
promises.
:::

If you've found a way to break into LedFx, don't post it: [tell the developers
privately](https://github.com/LedFx/LedFx/security/advisories/new).

## What others need to know

- **What you did**, step by step, so that somebody else can do the same.
- **What happened**, and what you expected. A screenshot or a short video helps.
- **Your version and computer.** On Discord: open **Settings**, then **About**, press **Copy** next to
  **Your LedFx**, and paste it into your post. With an older LedFx, say which computer it runs on and how
  you installed it, such as with the Windows installer, as the Mac app or with Docker.
- **Your lights**: the brand, how many LEDs, and the WLED version if they run WLED.
- **The log**, and often **your settings**: the file below contains both.

## One file with everything

1. Open **Settings**, then **About**, and press **Report file**. It's also under **Log**.
2. Press **Start recording**.
3. Make the problem happen. You can go to any page of LedFx, close it, or use it on another device: LedFx goes on
   recording, and every page shows that it does.
4. Press **Stop and save**, at the top of every page. If you forget, the recording stops by itself after 10 minutes,
   and LedFx keeps it for an hour. If you restart LedFx, it's gone.
5. Look through the file: press a part to read it. Then drop it into your report or your post.

If LedFx crashed, you don't need to record anything: press **Save the file** instead. The log already has what
happened.

It contains the log, your settings, your lights, the LedFx version, the operating system and the processor's name.
From the recording, it has a more detailed log, how fast each light was and when it was slowest, how busy the computer
was, and how many pages and OBS sources were showing your lights. LedFx
leaves out passwords and keys, and replaces names and addresses with words such as `[Light 1]` or
`[Address 2]`, using the same word each time. But no program catches everything, so look through it before you
post it. The log shows the times when LedFx was running, which can reveal when you're at home. LedFx doesn't send
the file to anyone. Lines written to the log by a LedFx before 3.0.0 are left out.

### If LedFx doesn't start

A command creates the same file without a recording, as LedFx isn't running then. It tells you where the file is, and exits. It works even with a damaged `config.json`,
and can take a few seconds.

- **Windows, with the installer:** in PowerShell:
  ```powershell
  & "$env:LOCALAPPDATA\LedFx\current\LedFx.exe" --support-package
  ```
  The prompt comes back at once, but LedFx is still working: wait until it says where the file is.
- **Windows, from the zip file:** in PowerShell, in the folder that contains `LedFx.exe`:
  ```powershell
  .\LedFx.exe --support-package
  ```
- **Mac app:** in Terminal:
  ```bash
  /Applications/LedFx.app/Contents/MacOS/LedFx --support-package
  ```
- **uv or pip:**
  ```bash
  ledfx --support-package
  ```
- **Docker,** with your container's name instead of `ledfx`, and the image you use:
  ```bash
  docker run --rm --volumes-from ledfx --entrypoint ledfx ghcr.io/ledfx/ledfx:latest -c /home/ledfx/ledfx-config --support-package
  ```
  Then copy the file out, using the name LedFx gave:
  ```bash
  docker cp ledfx:/home/ledfx/ledfx-config/ledfx-support-2026-12-29.zip .
  ```
- **Home Assistant:** there is no command. Copy what the app's **Log** tab shows in Home Assistant.
  Nothing is removed from it, so check it for names, addresses and passwords first.

Without Docker, the file is in your home folder. If you start LedFx with `-c` and a folder, add the same before
`--support-package`. Unzip the file and look through it before you post it.

### With a LedFx before 3.0.0

It can't make this file. Get the log and your settings separately, as below. They contain your names and
addresses.

## The log

It shows what LedFx did, and what went wrong.

1. Repeat what isn't working.
2. Open **Settings**, then **Log**, and press **Save as a file**.

That gives you the last 100 lines, plus anything added while the page is open. The whole log is the file
`ledfx.log` in [LedFx's folder](../troubleshoot/trouble.md#where-ledfx-keeps-its-files). Send that if
LedFx doesn't start, or if the problem happened a while ago.

LedFx 3 leaves passwords and keys out of its log. But the names of your lights, IP addresses and folders are
in it, so look through it before you post it.

:::{warning}
Versions of LedFx before 3.0.0 can write keys and passwords to the log, such as a Hue bridge's or a
Nanoleaf's key. Look through the log for them before you post it: search for `auth_token`, `username`,
`clientkey` and `password`, and remove what comes after them.
:::

If someone asks you for a more detailed log, start LedFx with the `-vv` option and repeat what
isn't working: see [Command line options](../launch.md). Then send `ledfx.log`.

## Your settings

Send an export, not the `config.json` file.

1. Open **Settings**. Under **Backup**, press **Export…**.
2. Leave **With passwords and keys** off.

:::{warning}
Don't post `config.json`, or a file that starts with `config_backup_`. They contain passwords
and keys as plain text, for example for your MQTT broker, Music Assistant, Hue bridge and Nanoleaf.
An export from LedFx 2 contains them too.
:::

An export without passwords still has the names and IP addresses of your lights and servers, your
user name for an MQTT broker, the web addresses of your pictures, and the songs that start a scene.
It's a text file: edit out anything you don't want to share.

### If LedFx doesn't start, or can't export

Say so, and send the log first. If someone needs `config.json` as well, make a copy of it and open the
copy in a text editor. Look for these names, and delete whatever is between the quotation marks after them:

- `password`, `token` and `auth_token`
- `username` and `clientkey`
- `server_url` and `ip_address`, if there is a password or a key in the address

If you've posted one before, change the passwords in it and create new keys.
