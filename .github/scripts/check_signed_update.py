"""Check the update in a folder as LedFx does before it installs one.

Usage: uv run python .github/scripts/check_signed_update.py VERSION FOLDER
FOLDER has the package and the signed list. The key has to be in this checkout's
ledfx/update_source.json.
"""

import hashlib
import sys
from pathlib import Path

from ledfx.signed_update import check_update
from ledfx.update_list import list_name, read_list, update_source


def main(version: str, folder: Path) -> None:
    answer = (folder / list_name(version)).read_bytes()
    signed = check_update(answer, update_source().keys, wanted=version, running="0")
    package = (folder / signed.file_name).read_bytes()
    found = len(package), hashlib.sha256(package).hexdigest()
    if found != (signed.size, signed.sha256):
        sys.exit(f"{signed.file_name} is not the package that was signed")
    names = [signature.key for signature in read_list(answer)[1]]
    print(f"Signed with the key {', '.join(names)}, and LedFx takes it: {signed}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], Path(sys.argv[2]))
