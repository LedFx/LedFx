"""Config directory and file locations, logging setup and core constants."""

import logging
import os
import sys

_LOGGER = logging.getLogger(__name__)

CONFIG_DIRECTORY = ".ledfx"

PRIVATE_KEY_FILE = "privkey.pem"
CHAIN_KEY_FILE = "fullchain.pem"


# Transmission types for pixel visualisation on frontend
class Transmission:
    BASE64_COMPRESSED = "compressed"
    UNCOMPRESSED = "uncompressed"


def get_default_config_directory() -> str:
    """
    Get the default configuration directory.

    Returns:
        str: The default configuration directory path.
    """

    base_dir = os.getenv("APPDATA") if os.name == "nt" else os.path.expanduser("~")
    return os.path.join(base_dir, CONFIG_DIRECTORY)


def get_log_file_location(config_dir: str) -> str:
    """
    Returns the absolute file path of the log file.

    Args:
        config_dir (str): The directory where the log file should be located.

    Returns:
        str: The absolute file path of the log file.
    """
    log_file_path = os.path.abspath(os.path.join(config_dir, "ledfx.log"))
    return log_file_path


def get_ssl_certs(config_dir: str) -> tuple[str, str] | None:
    """
    Finds ssl certificate files in the specified config directory, and logs
    what is missing if only some are there.

    Args:
        config_dir (str): The path to the config directory.

    Returns:
        tuple: A tuple containing the paths to the chain and key files if they exist, otherwise None.
    """
    ssl_dir = os.path.join(config_dir, "ssl")

    if not os.path.isdir(ssl_dir):
        return None

    try:
        files = os.listdir(ssl_dir)
    except OSError as error:
        _LOGGER.error("HTTPS is off: LedFx can't read %s: %s.", ssl_dir, error.strerror)
        return None
    if not files:
        return None

    chain_path = os.path.join(ssl_dir, CHAIN_KEY_FILE)
    key_path = os.path.join(ssl_dir, PRIVATE_KEY_FILE)
    # False for a link too, if what it leads to is not there.
    missing = [
        os.path.basename(path)
        for path in (chain_path, key_path)
        if not os.path.isfile(path)
    ]
    if missing:
        _LOGGER.error(
            "HTTPS is off: LedFx finds no %s in %s, or only a link that leads nowhere.",
            " and no ".join(missing),
            ssl_dir,
        )
        return None
    return (chain_path, key_path)


def ensure_config_directory(config_dir: str) -> None:
    """
    Validate that the config directory is valid.

    Args:
        config_dir (str): The path to the config directory.

    Raises:
        OSError: If unable to create the configuration directory.

    """
    # If an explicit path is provided simply check if it exist and failfast
    # if it doesn't. Otherwise, if we have the default directory attempt to
    # create the file
    if not os.path.isdir(config_dir):
        try:
            os.mkdir(config_dir)
        except OSError:
            _LOGGER.critical(
                "Unable to create configuration directory at %s. Shutting down.",
                config_dir,
            )
            # Exit with code 1 to indicate that there was an error creating the configuration directory.
            sys.exit(1)
