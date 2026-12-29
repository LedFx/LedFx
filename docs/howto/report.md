# Report a problem

Ask on [Discord](https://discord.gg/xyyHEquZKQ), in the channel **#help_and_support**, if you
aren't sure what is wrong. Make a post of your own there, so that others with the same problem
find it.

If you found a mistake in LedFx, open **Settings**, then **About**, and press **Report a problem**. A
form opens on GitHub, where you need an account. It asks you for what is below, and has the version of
LedFx, the system of its computer and how you installed it filled in. If LedFx doesn't start, [open the
form yourself](https://github.com/LedFx/LedFx/issues/new?template=bug_report.yml).

:::{warning}
Scammers answer reports too, and sound helpful. Never run a command that a stranger posts, whatever it
promises.
:::

If you found a way to break into LedFx, don't post it: [tell the developers in
private](https://github.com/LedFx/LedFx/security/advisories/new).

## What others need to know

- **What you did**, step by step, so that somebody else can do the same.
- **What happened**, and what you expected. A screenshot or a short video helps.
- **Your version and computer.** On Discord: open **Settings**, then **About**, press **Copy** beside
  **Your LedFx**, and paste it into your post. On an older LedFx, add which computer it runs on, and how
  you installed it, such as with the Windows setup, as the Mac app or with Docker.
- **Your lights**: the make, how many LEDs, and the version of WLED if they have it.
- **The log**, and often **your settings**. How to get them is below.

## The log

It says what LedFx did, and what went wrong.

1. Do again what doesn't work.
2. Open **Settings**, then **Log**, and press **Save as a file**.

That is the last 100 lines, and what comes while the page is open. The whole log is the file
`ledfx.log` in [LedFx's folder](../troubleshoot/trouble.md#where-ledfx-keeps-its-files). Send that if
LedFx doesn't start, or if the problem was some time ago.

LedFx 3 leaves passwords and keys out of its log. Names of your lights, IP addresses and folders are
in it, so look through it before you post it.

:::{warning}
Before version 3.0.0, LedFx can write keys and passwords into its log, such as the key of a Hue bridge or a
Nanoleaf. Look through the log for them before you post it: search for `auth_token`, `username`,
`clientkey` and `password`, and take out what comes after.
:::

If somebody asks you for a more detailed log, start LedFx with the option `-vv`, and do again what
doesn't work: see [Command line options](../launch.md). Then send `ledfx.log`.

## Your settings

Send an export, not the file `config.json`.

1. Open **Settings**. Under **Backup**, press **Export…**.
2. Leave **With passwords and keys** off.

:::{warning}
Don't post `config.json`, or a file that starts with `config_backup_`. Passwords and keys are
in there as plain text: those of your MQTT broker, Music Assistant, Hue bridge and Nanoleaf, for
example. An export from LedFx 2 has them too.
:::

An export without passwords still has the names and IP addresses of your lights and servers, your
user name at an MQTT broker, the web addresses of your pictures, and the songs that start a scene.
It is a text file: change what you don't want to show.

### If LedFx doesn't start, or can't export

Say so, and send the log first. If somebody needs `config.json` as well, make a copy of it and open the
copy in a text editor. Look for these names, and delete what is between the quotation marks after them:

- `password`, `token` and `auth_token`
- `username` and `clientkey`
- `server_url` and `ip_address`, if there is a password or a key in the address

If you posted one before, change the passwords in it, and make new keys.
