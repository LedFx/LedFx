# Command Line Options

LedFx needs no options. With them, you can change how it starts.

| Option | What it does |
|---|---|
| `--open-ui` | Opens LedFx's page in your browser |
| `-p`, `--port` | The port of the page, such as `--port 9000`. Without it, the one in the settings: 8888, unless you changed it |
| `-p_s`, `--port_secure` | The same for HTTPS: 8443. LedFx listens there only with a certificate: see [LedFx over HTTPS](howto/https.md) |
| `--host` | The address of this computer that LedFx listens on. Without it, **Listen on** in the settings: `0.0.0.0`, which is all of them. With `127.0.0.1`, no other computer or phone reaches LedFx |
| `-c`, `--config` | Another folder for the settings |
| `--offline` | Sends no crash reports, never checks for updates and doesn't look for devices, whatever the settings say. A search that you start yourself still works |
| `--pause-all` | Sends no effects to the lights until you switch on **Send to the lights** in the settings. LedFx sends black meanwhile, or nothing at all if you switched **Dark when a light stops** off |
| `--clear-effects` | Turns off the effects that ran before. A **Scene at the start**, if you chose one, still starts |
| `--clear-config` | Starts with new, empty settings. The old ones stay in the same folder, in a file that begins with `config_backup_DELETE`. |
| `--crash-reports yes`, or `no` | Whether LedFx sends [crash reports](privacy.md#crash-reports) to its developers. LedFx remembers the answer. In a shortcut, it counts again at each start |
| `--check-for-updates yes`, or `no` | Whether LedFx [looks for a new version](privacy.md#the-look-for-a-new-version) by itself, when it starts and about once a day. The same goes for this answer |
| `--tray`, `--no-tray` | With or without the icon beside the clock, or in the menu bar of a Mac. The downloads for Windows and Mac have it by themselves |
| `--support-package` | Writes a zip file for a [report about a problem](howto/report.md) into your home folder, or in a container into the folder with the settings, says where it is, and stops. It has the log and the settings, without passwords and names. Works when LedFx doesn't start. For another folder, add it: `--support-package D:\Files` |
| `-v`, `-vv` | Writes more into the log, or everything |
| `--version` | Says which version this is, and stops |

Use `--clear-config` and `--clear-effects` for one start only. In a shortcut, a service or the command of a
container they count each time that starts, so take them out again afterwards.

When LedFx for Windows has updated itself, it starts again with the same options, but without
`--clear-config`, `--clear-effects`, `--crash-reports`, `--check-for-updates` and `--open-ui`. If you run
two LedFx from the same installation, the update ends both of them, and starts only the one in which you asked for it.

`ledfx --help` lists all of them, also those for LedFx's developers.

## Add an option

**Windows, with the setup:** right-click LedFx's icon on the desktop, and choose **Properties**. At the
end of **Target**, after the quotation mark, type a space and the option:

``` text
"C:\Users\You\AppData\Local\LedFx\current\LedFx.exe" --port 9000
```

**Mac, with the app:** the program is inside the app. In a terminal:

``` console
$ /Applications/LedFx.app/Contents/MacOS/LedFx --port 9000
```

**Installed with uv:** type it after `ledfx`:

``` console
$ ledfx --port 9000
```

## Start LedFx with the computer

**Windows, with the setup:** tick **Start on login** in the setup. You can run it again for that.

**Windows, installed with uv, or with an option:** press the Windows key and R, type `shell:startup`, and
press Enter. In the folder that opens, make a shortcut to
`%USERPROFILE%\.local\bin\ledfx.exe`, or put a copy of LedFx's icon from the desktop there. **Start on login** has
to be off in the setup then, or LedFx starts twice.

An update keeps the options in LedFx's icons.

**Mac, with the app:** open **System Settings > General > Login Items & Extensions**, press the button
to add one under the login items, and choose LedFx.

**Linux, installed with uv:**

1.  Run `mkdir -p ~/.config/systemd/user`. In that folder, make the file `ledfx.service` with this in it.
    `%h` is your home folder:

    ``` ini
    [Unit]
    Description=LedFx

    [Service]
    ExecStart=%h/.local/bin/ledfx
    Restart=on-failure

    [Install]
    WantedBy=default.target
    ```

2.  Turn it on:

    ``` console
    $ systemctl --user enable --now ledfx
    ```

3.  LedFx now starts when you log in. On a computer that nobody logs in to, such as a Raspberry Pi
    without a screen, run this too:

    ``` console
    $ sudo loginctl enable-linger $USER
    ```

`systemctl --user stop ledfx` stops it, and `systemctl --user status ledfx` tells you how it is.
