"""
Entry point for LedFx.

WARNING WARNING WARNING WARNING WARNING WARNING WARNING WARNING WARNING
WARNING                                                         WARNING
WARNING  ⚠️⚠️⚠️ DO NOT USE SOUNDDEVICE WITHIN MAIN.PY ⚠️⚠️⚠️ WARNING
WARNING                                                         WARNING
WARNING WARNING WARNING WARNING WARNING WARNING WARNING WARNING WARNING

"""

import argparse
import ipaddress
import logging
import os
import sys
import threading
from logging.handlers import RotatingFileHandler

try:
    import psutil

    have_psutil = True
except ImportError:
    have_psutil = False

import ledfx.configuration.paths as config_helpers
from ledfx.api.origin_policy import TrustedProxy
from ledfx.consts import PROJECT_VERSION
from ledfx.core import LedFxCore
from ledfx.log_formatter import LogFormatter
from ledfx.utils import (
    currently_frozen,
    get_icon_path,
    log_packages,
    read_ledfx_dotenv,
)

_LOGGER = logging.getLogger(__name__)


def setup_logging(loglevel, config_dir):
    console_loglevel = loglevel or logging.WARNING
    console_logformat = "[%(levelname)-8s] %(name)-30s : %(message)s"

    file_loglevel = loglevel or logging.INFO
    file_logformat = "%(asctime)-8s %(name)-30s %(levelname)-8s %(message)s"

    root_logger = logging.getLogger()

    file_handler = RotatingFileHandler(
        config_helpers.get_log_file_location(config_dir),
        mode="a",  # append
        maxBytes=0.5 * 1000 * 1000,  # 512kB
        encoding="utf8",
        errors="backslashreplace",  # a traceback can hold half an emoji
        backupCount=5,  # once it hits 2.5MB total, start removing logs.
    )
    file_handler.setLevel(file_loglevel)  # set loglevel
    file_formatter = LogFormatter(file_logformat)
    file_handler.setFormatter(file_formatter)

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
        help="Automatically open the webinterface",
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
        help="The address to host LedFx web interface",
        default=None,
        type=str,
    )
    parser.add_argument(
        "--trusted-proxy",
        dest="trusted_proxy",
        metavar="ADDRESS",
        help="IP address of a server with a login of its own that shows LedFx's page, such as Home Assistant. It needs --proxy-port",
        default=None,
        type=_address_of_one_computer,
    )
    parser.add_argument(
        "--proxy-port",
        dest="proxy_port",
        metavar="PORT",
        help="A second port, only for the trusted proxy: people may reach it by any name",
        default=None,
        type=_port_to_open,
    )

    group = parser.add_mutually_exclusive_group()

    group.add_argument(
        "--tray",
        dest="tray",
        action="store_true",
        help="Force LedFx system tray icon",
    )

    group.add_argument(
        "--no-tray",
        dest="no_tray",
        action="store_true",
        help="Force no LedFx system tray icon",
    )

    parser.add_argument(
        "--offline",
        dest="offline_mode",
        action="store_true",
        help="Send no crash reports and don't check for updates, whatever the settings say",
    )
    parser.add_argument(
        "--crash-reports",
        dest="crash_reports",
        choices=("yes", "no"),
        help="Send crash reports to LedFx's developers, or don't. LedFx stores the answer: once is enough",
    )
    parser.add_argument(
        "--sentry-crash-test",
        dest="sentry_test",
        action="store_true",
        help="Crash LedFx, to test the crash reports of a LedFx that sends them",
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
        help="Launch LedFx, backup the config, clear the config, and continue with a clean startup",
    )

    parser.add_argument(
        "--clear-effects",
        dest="clear_effects",
        action="store_true",
        help="Launch LedFx, load the config, clear all active effects on all virtuals. Effect configurations are persisted, just turned off",
    )

    parser.add_argument(
        "--pause-all",
        dest="pause_all",
        action="store_true",
        help="Start Ledfx with all virtuals paused",
    )

    args = parser.parse_args()
    if (args.trusted_proxy is None) != (args.proxy_port is None):
        parser.error("--trusted-proxy and --proxy-port need each other")
    return args


def _address_of_one_computer(value: str) -> str:
    """The IP address, written as LedFx has that of a client, to compare the two."""
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"{value} is not an IP address of one computer"
        ) from None
    if isinstance(address, ipaddress.IPv6Address):
        if address.scope_id is not None:
            raise argparse.ArgumentTypeError(
                f"{value} has a network interface in it, which LedFx can't check"
            )
        address = address.ipv4_mapped or address
    if address.is_unspecified or address.is_multicast or value == "255.255.255.255":
        raise argparse.ArgumentTypeError(f"{value} stands for more than one computer")
    return str(address)


def _port_to_open(value: str) -> int:
    """Not 0, for which the system picks a port: LedFx knows the proxy by its port."""
    if not value.isdecimal() or not 1 <= int(value) <= 65535:
        raise argparse.ArgumentTypeError(f"{value} is not a port from 1 to 65535")
    return int(value)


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
    config_helpers.ensure_config_directory(args.config)
    setup_logging(args.loglevel, config_dir=args.config)
    read_ledfx_dotenv()
    if _LOGGER.isEnabledFor(logging.DEBUG):
        log_packages()
    # Set some process priority optimisations
    if have_psutil:
        p = psutil.Process(os.getpid())
        if psutil.WINDOWS:
            try:
                p.nice(psutil.HIGH_PRIORITY_CLASS)
            except psutil.Error:
                _LOGGER.info(
                    "Unable to set priority, please run as Administrator if you are experiencing frame rate issues"
                )
            # p.ionice(psutil.IOPRIO_HIGH)
        elif psutil.LINUX:
            try:
                p.nice(15)
                p.ionice(psutil.IOPRIO_CLASS_RT, value=7)
            except psutil.Error:
                _LOGGER.info(
                    "Unable to set priority, please run as root or use sudo if you are experiencing frame rate issues",
                )
        else:
            p.nice(15)

    # A crash in the tray's thread would leave the icon there.
    no_tray = args.no_tray or args.sentry_test
    if (args.tray or currently_frozen()) and not no_tray:
        # If pystray is imported on a device that can't display it, it explodes. Catch it
        try:
            import pystray
        except Exception as Error:  # noqa: BLE001
            msg = f"Unable to create tray icon. Error: {Error}. Try launching LedFx via --no-tray option."
            _LOGGER.critical(msg)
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
        setup_thread: threading.Thread | None = None

        def setup_tray(icon: pystray.Icon) -> None:
            nonlocal exit_code, setup_thread
            setup_thread = threading.current_thread()
            exit_code = entry_point(icon)

        icon.run(setup=setup_tray)
        # pystray discards setup's result, and stop can release the tray loop
        # before the setup thread has returned its exit code.
        if setup_thread is not None:
            setup_thread.join(timeout=icon.SETUP_THREAD_TIMEOUT)
        return exit_code
    else:
        return entry_point()


def entry_point(icon=None):
    # have to re-parse args here :/ no way to pass them through pysicon's setup
    args = parse_args()

    if icon:
        icon.visible = True

    crash_reports = None if args.crash_reports is None else args.crash_reports == "yes"
    proxy = None
    if args.trusted_proxy is not None:
        proxy = TrustedProxy(args.trusted_proxy, args.proxy_port)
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
            clear_config=args.clear_config,
            clear_effects=args.clear_effects,
            offline_mode=args.offline_mode,
            crash_reports=crash_reports,
            proxy=proxy,
        )
        # A client can change the answer before it restarts LedFx.
        crash_reports = None

        if args.sentry_test:
            _LOGGER.warning("Steering LedFx into a brick wall.")
            _ = 1 / 0

        exit_code = ledfx.start(open_ui=args.open_ui, pause_all=args.pause_all)
        # Left open, each restart would keep the loop's sockets. A thread that
        # outlives the stop (a hung driver's) posts with call_on_loop, which
        # drops the call.
        ledfx.loop.close()

    if icon:
        icon.stop()

    # Normal user shutdowns remain successful; CI success is only valid in CI mode.
    if exit_code in (2, 3, 6) or (args.ci_smoke_test and exit_code == 5):
        return 0
    return exit_code if exit_code is not None else 1


if __name__ == "__main__":
    sys.exit(main())
