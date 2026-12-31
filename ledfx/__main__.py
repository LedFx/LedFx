"""
Entry point for LedFx.

WARNING WARNING WARNING WARNING WARNING WARNING WARNING WARNING WARNING
WARNING                                                         WARNING
WARNING  ⚠️⚠️⚠️ DO NOT USE SOUNDDEVICE WITHIN MAIN.PY ⚠️⚠️⚠️ WARNING
WARNING                                                         WARNING
WARNING WARNING WARNING WARNING WARNING WARNING WARNING WARNING WARNING

"""

from ledfx.windows_app import answer_velopack

# Before the imports that take long: Velopack starts LedFx too, and doesn't wait for ever.
VELOPACK_PROBLEM = answer_velopack()

import argparse
import logging
import os
import sys
import threading

if any(option.partition("=")[0] == "--support-package" for option in sys.argv):
    # Or the imports below start PortAudio, which can be why LedFx doesn't start. The
    # support package needs no sound.
    os.environ["LEDFX_SENDSPIN_ONLY"] = "1"

from logging.handlers import RotatingFileHandler
from types import TracebackType

try:
    import psutil

    have_psutil = True
except ImportError:
    have_psutil = False

import ledfx.configuration.paths as config_helpers
from ledfx.consts import PROJECT_VERSION
from ledfx.core import LedFxCore
from ledfx.log_formatter import LogFormatter
from ledfx.log_records import RecordHandler
from ledfx.power import UPDATE_EXIT_CODE
from ledfx.self_update import hand_over
from ledfx.utils import (
    currently_frozen,
    get_icon_path,
    log_packages,
    read_ledfx_dotenv,
    runs_in_container,
)

_LOGGER = logging.getLogger(__name__)


def _whose_folder(config_dir: str) -> str:
    """What to do when the user of the container can't write to its settings. A
    folder that Docker makes on the host belongs to root, for example."""
    user = f"{os.getuid()}:{os.getgid()}"
    return (
        f"LedFx can't write to {config_dir}. In this container it runs as the user"
        f" {user}, and this folder, or a file in it, belongs to another user.\n"
        "To fix this, run this once on the computer where Docker runs, with your"
        " container's name instead of ledfx, and then start the container again:\n"
        f"docker run --rm --volumes-from ledfx busybox chown -R {user} {config_dir}"
    )


def _log_the_end(error: BaseException | None) -> None:
    """Python itself writes such an error to the console, which LedFx on Windows
    doesn't have."""
    _LOGGER.error(
        "%s: an error, and the thread ended",
        threading.current_thread().name,
        exc_info=error,
    )


def log_the_end_of_a_thread(args: threading.ExceptHookArgs) -> None:
    """threading.excepthook"""
    if not issubclass(args.exc_type, SystemExit):  # as Python's own one does
        _log_the_end(args.exc_value)


def log_the_end_of_the_main_thread(
    kind: type[BaseException], error: BaseException, stack: TracebackType | None
) -> None:
    """sys.excepthook"""
    if issubclass(kind, KeyboardInterrupt):
        sys.__excepthook__(kind, error, stack)
    else:
        _log_the_end(error)


def setup_logging(loglevel, config_dir):
    console_loglevel = loglevel or logging.WARNING
    console_logformat = "[%(levelname)-8s] %(name)-30s : %(message)s"

    file_loglevel = loglevel or logging.INFO
    file_logformat = "%(asctime)-8s %(name)-30s %(levelname)-8s %(message)s"

    root_logger = logging.getLogger()

    try:
        file_handler = RotatingFileHandler(
            config_helpers.get_log_file_location(config_dir),
            mode="a",  # append
            maxBytes=500_000,
            encoding="utf8",
            errors="backslashreplace",  # a traceback can hold half an emoji
            backupCount=5,  # once it hits 2.5MB total, start removing logs.
        )
    except PermissionError:
        if not runs_in_container():
            raise
        sys.exit(_whose_folder(os.path.abspath(config_dir)))
    file_handler.setLevel(file_loglevel)  # set loglevel
    file_formatter = LogFormatter(file_logformat)
    file_handler.setFormatter(file_formatter)

    record_handler = RecordHandler(config_helpers.get_log_file_location(config_dir))
    record_handler.setLevel(file_loglevel)

    console_handler = logging.StreamHandler()
    console_handler.setLevel(console_loglevel)  # set loglevel
    console_formatter = LogFormatter(console_logformat)  # a simple console format
    console_handler.setFormatter(
        console_formatter
    )  # tell the console_handler to use this format

    # add the handlers to the root logger
    root_logger.setLevel(logging.DEBUG)
    root_logger.addHandler(console_handler)
    root_logger.addHandler(file_handler)
    root_logger.addHandler(record_handler)
    threading.excepthook = log_the_end_of_a_thread
    sys.excepthook = log_the_end_of_the_main_thread

    # Suppress some of the overly verbose logs
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    logging.getLogger("zeroconf").setLevel(logging.WARNING)
    logging.getLogger("lifx").setLevel(logging.WARNING)
    logging.getLogger("PIL").setLevel(logging.WARNING)
    # Its debug lines have the URL of every request, and a Hue bridge takes its
    # key in there.
    logging.getLogger("urllib3").setLevel(logging.WARNING)

    global _LOGGER
    _LOGGER = logging.getLogger(__name__)


def parse_args():
    parser = argparse.ArgumentParser(description="A Networked LED Effect Controller")

    parser.add_argument(
        "--version",
        action="version",
        version=f"LedFx {PROJECT_VERSION}",
    )
    parser.add_argument(
        "-c",
        "--config",
        dest="config",
        help="Directory that contains the configuration files",
        default=config_helpers.get_default_config_directory(),
        type=str,
    )
    parser.add_argument(
        "--open-ui",
        dest="open_ui",
        action="store_true",
        help="Open the web interface automatically",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        dest="loglevel",
        help="set loglevel to INFO",
        action="store_const",
        const=logging.INFO,
    )
    parser.add_argument(
        "-vv",
        "--very-verbose",
        dest="loglevel",
        help="set loglevel to DEBUG",
        action="store_const",
        const=logging.DEBUG,
    )
    parser.add_argument(
        "-p",
        "--port",
        dest="port",
        help="Web interface port (HTTP)",
        default=None,
        type=int,
    )
    parser.add_argument(
        "-p_s",
        "--port_secure",
        dest="port_s",
        help="Web interface port (HTTPS)",
        default=None,
        type=int,
    )
    parser.add_argument(
        "--host",
        dest="host",
        help="The address that LedFx's web interface listens on",
        default=None,
        type=str,
    )

    group = parser.add_mutually_exclusive_group()

    group.add_argument(
        "--tray",
        dest="tray",
        action="store_true",
        help="Always show LedFx's icon in the system tray",
    )

    group.add_argument(
        "--no-tray",
        dest="no_tray",
        action="store_true",
        help="Never show LedFx's icon in the system tray",
    )

    parser.add_argument(
        "--offline",
        dest="offline_mode",
        action="store_true",
        help="Don't send crash reports, check for updates or look for devices, whatever the settings say",
    )
    parser.add_argument(
        "--crash-reports",
        dest="crash_reports",
        choices=("yes", "no"),
        help="Send crash reports to LedFx's developers, or don't. LedFx remembers the answer, so once is enough",
    )
    parser.add_argument(
        "--check-for-updates",
        dest="check_for_updates",
        choices=("yes", "no"),
        help="Check for a new version of LedFx at startup and once a day, or don't. LedFx remembers the answer, so once is enough",
    )
    parser.add_argument(
        "--support-package",
        dest="support_package",
        metavar="FOLDER",
        nargs="?",
        const="",
        help="Write a zip file for a problem report to FOLDER, or else to your home folder (in a container: to the settings folder), and exit. It contains the log and the settings, without passwords and names. Works even when LedFx doesn't start",
        default=None,
    )
    parser.add_argument(
        "--sentry-crash-test",
        dest="sentry_test",
        action="store_true",
        help="Crash LedFx on purpose, to test crash reports when LedFx sends them",
    )
    parser.add_argument(
        "--ci-smoke-test",
        dest="ci_smoke_test",
        action="store_true",
        help="Launch LedFx, check that it serves both of its web pages, and exit after 5 seconds",
    )

    parser.add_argument(
        "--dump-schemas",
        dest="dump_schemas",
        metavar="PATH",
        help="Write every config JSON Schema (as served by /api/schemas) to PATH and exit",
        default=None,
    )

    parser.add_argument(
        "--dump-v2-schemas",
        dest="dump_v2_schemas",
        metavar="PATH",
        help="Write every settings schema of /api/v2 (as served by /api/v2/schemas) to PATH and exit",
        default=None,
    )

    parser.add_argument(
        "--dump-asyncapi",
        dest="dump_asyncapi",
        metavar="PATH",
        help="Write the AsyncAPI document of the /api/v2 websocket (as served by /api/v2/asyncapi.json) to PATH and exit",
        default=None,
    )

    parser.add_argument(
        "--dump-openapi",
        dest="dump_openapi",
        metavar="PATH",
        help="Write the /api/v2 OpenAPI document (as served by /api/v2/openapi.json) to PATH and exit",
        default=None,
    )

    parser.add_argument(
        "--clear-config",
        dest="clear_config",
        action="store_true",
        help="Launch LedFx, back up the config, clear it, and continue with a clean startup",
    )

    parser.add_argument(
        "--clear-effects",
        dest="clear_effects",
        action="store_true",
        help="Launch LedFx, load the config, and turn off the active effects on all lights. Their settings are kept",
    )

    parser.add_argument(
        "--pause-all",
        dest="pause_all",
        action="store_true",
        help="Start LedFx with all lights paused",
    )

    return parser.parse_args()


def _dump_document(document: object, path: str, *, sort_keys: bool = True) -> None:
    """Write an API document as it is committed. The file is replaced in one
    step, so a failure never truncates it. newline="\n": the same bytes on
    every OS."""
    import json
    from pathlib import Path

    out = Path(path)
    tmp = out.with_name(out.name + ".tmp")
    try:
        text = json.dumps(document, indent=2, sort_keys=sort_keys)
        tmp.write_text(text + "\n", encoding="utf-8", newline="\n")
        tmp.replace(out)
    finally:
        tmp.unlink(missing_ok=True)


def main():
    """
    Main entry point allowing external calls
    """

    args = parse_args()
    if args.dump_schemas:
        import json

        from ledfx.api.schemas import build_schemas
        from ledfx.api.v2.core.registry import load_plugin_registries

        load_plugin_registries()
        with open(args.dump_schemas, "w", encoding="utf-8") as file:
            json.dump(build_schemas(), file, indent=2)
        return 0
    if args.dump_openapi:
        from ledfx.api.v2.core.registry import build_standalone_spec

        _dump_document(build_standalone_spec(), args.dump_openapi)
        return 0
    if args.dump_v2_schemas:
        from ledfx.api.v2.core.registry import build_standalone_schemas

        # Not sorted: forms show the settings in the order of the schema.
        _dump_document(
            build_standalone_schemas(), args.dump_v2_schemas, sort_keys=False
        )
        return 0
    if args.dump_asyncapi:
        from ledfx.api.v2.core.registry import build_standalone_asyncapi

        _dump_document(build_standalone_asyncapi(), args.dump_asyncapi)
        return 0
    if args.support_package is not None:
        from ledfx.support_package import write_support_package

        read_ledfx_dotenv()  # whether it is a release, and its commit
        # Before setup_logging: this LedFx writes nothing into the log.
        return write_support_package(args.config, args.support_package)
    config_helpers.ensure_config_directory(args.config)
    setup_logging(args.loglevel, config_dir=args.config)
    if VELOPACK_PROBLEM is not None:
        _LOGGER.warning(
            "LedFx can't update itself, as Velopack didn't start: %s", VELOPACK_PROBLEM
        )
    read_ledfx_dotenv()
    if _LOGGER.isEnabledFor(logging.DEBUG):
        log_packages()
    # Elsewhere a higher priority needs root, which LedFx should not run as.
    if have_psutil and psutil.WINDOWS:
        p = psutil.Process(os.getpid())
        try:
            p.nice(psutil.HIGH_PRIORITY_CLASS)
        except psutil.Error:
            _LOGGER.info(
                "Unable to set priority, please run as Administrator if you are experiencing frame rate issues"
            )
        # p.ionice(psutil.IOPRIO_HIGH)

    if (args.tray or currently_frozen()) and not args.no_tray:
        # If pystray is imported on a device that can't display it, it explodes. Catch it
        try:
            import pystray
        except Exception as Error:  # noqa: BLE001
            msg = f"Unable to create tray icon. Error: {Error}. Try launching LedFx via --no-tray option."
            _LOGGER.critical("%s", msg)
            # Exit with code 3 to indicate that there was an error creating the tray icon.
            sys.exit(3)

        from PIL import Image

        icon_class = pystray.Icon
        if sys.platform == "darwin":
            from ledfx.mac_tray import Icon as icon_class

        icon_location = get_icon_path("tray.png")

        icon = icon_class("LedFx", icon=Image.open(icon_location), title="LedFx")
    else:
        icon = None

    if icon:
        exit_code = 1
        crash: BaseException | None = None
        setup_thread: threading.Thread | None = None

        def setup_tray(icon: pystray.Icon) -> None:
            nonlocal exit_code, crash, setup_thread
            setup_thread = threading.current_thread()
            setup_thread.name = "Main loop"  # the tray needs the main thread
            try:
                exit_code = entry_point(icon)
            except BaseException as error:  # noqa: BLE001 - raised again below
                crash = error
                # Or the icon stays, and the process with it.
                icon.stop()

        icon.run(setup=setup_tray)
        # pystray discards setup's result, and stop can release the tray loop
        # before the setup thread has returned its exit code.
        if setup_thread is not None:
            setup_thread.join(timeout=icon.SETUP_THREAD_TIMEOUT)
        if crash is not None:
            # On the main thread, a LedFx for Windows shows a window with it.
            raise crash
        return exit_code
    else:
        return entry_point()


def _yes_or_no(option: str | None) -> bool | None:
    """The answer in an option that takes yes or no. None if it wasn't given."""
    return None if option is None else option == "yes"


def entry_point(icon=None):
    # have to re-parse args here :/ no way to pass them through pysicon's setup
    args = parse_args()

    if icon:
        icon.visible = True

    crash_reports = _yes_or_no(args.crash_reports)
    check_for_updates = _yes_or_no(args.check_for_updates)
    clear_config: bool = args.clear_config
    clear_effects: bool = args.clear_effects
    pause_all: bool = args.pause_all
    exit_code = 4
    while exit_code == 4:
        _LOGGER.info("LedFx Core is initializing")

        ledfx = LedFxCore(
            config_dir=args.config,
            host=args.host,
            port=args.port,
            port_s=args.port_s,
            icon=icon,
            ci_testing=args.ci_smoke_test,
            clear_config=clear_config,
            clear_effects=clear_effects,
            offline_mode=args.offline_mode,
            crash_reports=crash_reports,
            check_for_updates=check_for_updates,
        )
        # Not again when a client restarts LedFx: it can have changed the answers,
        # imported a config or started effects before.
        crash_reports = check_for_updates = None
        clear_config = clear_effects = False

        if args.sentry_test:
            _LOGGER.warning("Steering LedFx into a brick wall.")
            raise ZeroDivisionError("division by zero")

        exit_code = ledfx.start(open_ui=args.open_ui, pause_all=pause_all)
        if exit_code in (4, UPDATE_EXIT_CODE):
            # Until a client lets it send to the lights again.
            pause_all = pause_all and ledfx.virtuals.paused
        # Left open, each restart would keep the loop's sockets. A thread that
        # outlives the stop (a hung driver's) posts with call_on_loop, which
        # drops the call.
        ledfx.loop.close()
        # A restart installs it too. Not when somebody quits LedFx.
        if exit_code in (4, UPDATE_EXIT_CODE) and ledfx.ready_update is not None:
            exit_code = hand_over(ledfx, ledfx.ready_update)

    if icon:
        icon.stop()

    # Normal user shutdowns remain successful; CI success is only valid in CI mode.
    if exit_code in (2, 3, 6, UPDATE_EXIT_CODE) or (
        args.ci_smoke_test and exit_code == 5
    ):
        return 0
    return exit_code if exit_code is not None else 1


if __name__ == "__main__":
    sys.exit(main())
