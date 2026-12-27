"""LedFx as its Windows setup installs it: with Velopack, in the user's own folder.

__main__.py imports this before anything else of LedFx, so the standard library has to do.
"""

import sys
from contextlib import suppress
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
# Where Windows notes what somebody turned off in the Task Manager or its settings.
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
RUN_NAME = "LedFx"  # installer/ledfx.nsi writes the same


def installation_folder() -> Path | None:
    """The folder that the setup installed this LedFx in, or None: it is another kind
    of installation. Velopack itself goes by the same files."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return None
    program = Path(sys.executable).parent
    folder = program.parent
    installed = (
        (program / "sq.version").is_file()
        and (folder / "Update.exe").is_file()
        and not (folder / ".portable").exists()
    )
    return folder if installed else None


def is_installed() -> bool:
    return installation_folder() is not None


def answer_velopack() -> str | None:
    """Do what Velopack needs at each start of an installed LedFx. It also starts LedFx
    when it installs, updates or removes it, and such a start ends in here.

    Returns why that failed, or None. LedFx runs without Velopack too: it only can't
    update itself then.
    """
    if not is_installed():
        return None
    try:
        import velopack

        app = velopack.App()
        # By default, a package that lies there is installed at the next start.
        app.set_auto_apply_on_startup(False)
        app.on_before_uninstall_fast_callback(_before_uninstall)
        app.run()
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as error:  # noqa: BLE001 - a panic in Rust is no Exception
        return repr(error)
    return None


def _before_uninstall(_version: str) -> None:
    if _login_command() == _own_command():
        set_start_on_login(False)


def starts_on_login() -> bool:
    """Whether Windows starts this LedFx when the user signs in. Only for an installed
    LedFx."""
    return _login_command() == _own_command() and not _turned_off_in_windows()


def set_start_on_login(on: bool) -> None:
    """Only for an installed LedFx."""
    _write_user_value(RUN_KEY, _own_command() if on else None)
    _write_user_value(APPROVED_KEY, None)


def _own_command() -> str:
    return f'"{sys.executable}"'


def _login_command() -> str | None:
    command = _user_value(RUN_KEY)
    return command if isinstance(command, str) else None


def _turned_off_in_windows() -> bool:
    state = _user_value(APPROVED_KEY)
    return isinstance(state, bytes) and bool(state) and state[0] % 2 == 1


def _user_value(path: str) -> object:
    if sys.platform == "win32":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                return winreg.QueryValueEx(key, RUN_NAME)[0]
        except FileNotFoundError:
            return None
    return None


def _write_user_value(path: str, value: str | None) -> None:
    """None deletes it."""
    if sys.platform == "win32":
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as key:
            if value is not None:
                winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, value)
            else:
                with suppress(FileNotFoundError):
                    winreg.DeleteValue(key, RUN_NAME)
