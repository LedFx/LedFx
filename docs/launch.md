# Command Line Options

LedFx doesn't need any options, but you can use them to change how it starts.

| Option | What it does |
|---|---|
| `--open-ui` | Opens LedFx's page in your browser |
| `-p`, `--port` | The port for the page, such as `--port 9000`. Without it, LedFx uses the one in the settings: 8888, unless you changed it. With `--port 0` it takes any free one, which its log names |
| `-p_s`, `--port_secure` | The same for HTTPS: 8443. LedFx only listens on it if it has a certificate: see [LedFx over HTTPS](howto/https.md) |
| `--host` | The address on this computer that LedFx listens on. Without it, LedFx uses **Listen on** in the settings: `0.0.0.0`, which means all of them. With `127.0.0.1`, no other computer or phone can reach LedFx |
| `-c`, `--config` | A different folder for the settings |
| `--offline` | Sends no crash reports, never checks for updates and doesn't look for devices, whatever the settings say. A search you start yourself still works |
| `--pause-all` | Doesn't send effects to the lights until you switch on **Send to the lights** in the settings. Until then, LedFx sends black, or nothing at all if you switched off **Dark when a light stops** |
| `--clear-effects` | Turns off the effects that were running before. A **Scene at startup**, if you chose one, still starts |
| `--clear-config` | Starts with new, empty settings. The old ones are kept in the same folder, in a file that begins with `config_backup_DELETE`. |
| `--crash-reports yes`, or `no` | Whether LedFx sends [crash reports](privacy.md#crash-reports) to its developers. LedFx remembers the answer. In a shortcut, it applies again at every start |
| `--check-for-updates yes`, or `no` | Whether LedFx [checks for a new version](privacy.md#the-look-for-a-new-version) automatically, when it starts and about once a day. The same applies to this answer |
| `--tray`, `--no-tray` | Shows or hides the icon beside the clock, or in the menu bar on a Mac. The Windows and Mac downloads show it without this option |
| `--support-package` | Writes a zip file for a [problem report](howto/report.md) to your home folder (in a container, to the settings folder), tells you where it is, and stops. It contains the log and the settings, without passwords or names. It works even when LedFx won't start. For a different folder, add it: `--support-package D:\Files` |
| `-v`, `-vv` | Writes more to the log, or everything |
| `--version` | Shows the version, and stops |

Use `--clear-config` and `--clear-effects` for a single start only. In a shortcut, a service or a container's
command, they apply every time it starts, so remove them again afterwards.

When LedFx for Windows has updated itself, it restarts with the same options, except
`--clear-config`, `--clear-effects`, `--crash-reports`, `--check-for-updates` and `--open-ui`. If you run
two copies of LedFx from the same installation, the update closes both, and restarts only the one you started the update from.

`ledfx --help` lists all of them, including those for LedFx's developers.

## Add an option

**Windows, with the installer:** right-click LedFx's icon on the desktop, and choose **Properties**. At the
end of **Target**, after the quotation mark, type a space and the option:

``` text
"C:\Users\You\AppData\Local\LedFx\current\LedFx.exe" --port 9000
```

**Mac, with the app:** the program is inside the app. Run it from a terminal:

``` console
$ /Applications/LedFx.app/Contents/MacOS/LedFx --port 9000
```

**Installed with uv:** type it after `ledfx`:

``` console
$ ledfx --port 9000
```

## Start LedFx with the computer

**Windows, with the installer:** tick **Start on login** in the installer. You can run it again to do that.

**Windows, installed with uv, or to start with an option:** press the Windows key and R, type `shell:startup`, and
press Enter. In the folder that opens, make a shortcut to
`%USERPROFILE%\.local\bin\ledfx.exe`, or put a copy of LedFx's icon from the desktop there. In that case, **Start on login**
must be off in the installer, or LedFx starts twice.

An update keeps the options that you added to LedFx's icons.

**Mac, with the app:** open **System Settings > General > Login Items & Extensions** (**Login Items** on
macOS 14), press the button to add a login item, and choose LedFx.

**Linux, installed with uv:**

1.  Run `mkdir -p ~/.config/systemd/user`. In that folder, create the file `ledfx.service` with this in it.
    `%h` stands for your home folder:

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

`systemctl --user stop ledfx` stops it, and `systemctl --user status ledfx` shows its status.
