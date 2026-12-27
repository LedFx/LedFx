"""What the user answered in LedFx's setup for Windows, about what LedFx may send by
itself. The setup leaves each answer in a file in the config folder."""

import logging
import os

_LOGGER = logging.getLogger(__name__)

CRASH_REPORTS_FILE = "crash-reports-answer.txt"
CHECK_FOR_UPDATES_FILE = "check-for-updates-answer.txt"


def take_answer_of_setup(
    config_dir: str, file_name: str, *, can_be_stored: bool
) -> bool | None:
    """The "yes" or "no" in this file of the setup. None without an answer.

    It counts once. The file of a yes is deleted here: a yes that can't be deleted,
    or can't be stored (can_be_stored), is no answer, as it could undo a later no. A
    no counts in any case. Its file stays, for delete_answers_of_setup once the no
    is stored."""
    path = os.path.join(config_dir, file_name)
    try:
        with open(path, encoding="ascii", errors="replace") as file:
            said = file.read(16).strip()
    except FileNotFoundError:
        return None
    except OSError as error:
        _LOGGER.warning("Could not read the setup's answer: %s", error)
        return None
    if said == "no":
        return False
    is_deleted = _delete(path)
    return True if said == "yes" and is_deleted and can_be_stored else None


def delete_answers_of_setup(config_dir: str) -> None:
    """Now that config.json has them."""
    for file_name in (CRASH_REPORTS_FILE, CHECK_FOR_UPDATES_FILE):
        _delete(os.path.join(config_dir, file_name))


def _delete(path: str) -> bool:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError as error:
        _LOGGER.warning("Could not delete the setup's answer: %s", error)
        return False
    return True
