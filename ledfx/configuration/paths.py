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
    Finds where the user's certificate for HTTPS belongs, if there is one.

    Args:
        config_dir (str): The path to the config directory.

    Returns:
        tuple: A tuple containing the paths to the chain and key files, or None if the folder for them is empty or not there. One of the files can be missing.
    """
    ssl_dir = os.path.join(config_dir, "ssl")

    try:
        if not os.listdir(ssl_dir):
            return None
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError:
        pass  # LedFx may not list the folder, but perhaps read the files in it
    return (
        os.path.join(ssl_dir, CHAIN_KEY_FILE),
        os.path.join(ssl_dir, PRIVATE_KEY_FILE),
    )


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
