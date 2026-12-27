"""Make up an update, to try a signing key with.

Usage: python3 .github/scripts/make_up_update.py FOLDER
FOLDER gets a package without any program in it, and the feed that Velopack would write
for it. The real key may sign it: it is version 0.0.1, and no LedFx goes back to that.
"""

import hashlib
import json
import sys
import zipfile
from pathlib import Path

VERSION = "0.0.1"


def main(folder: Path) -> None:
    folder.mkdir()
    package = folder / f"LedFx-{VERSION}-full.nupkg"
    with zipfile.ZipFile(package, "w") as files:
        files.writestr(
            "LedFx.nuspec",
            f"<package><metadata><id>LedFx</id><version>{VERSION}</version></metadata>"
            "</package>",
        )
    content = package.read_bytes()
    asset = {
        "PackageId": "LedFx",
        "Version": VERSION,
        "Type": "Full",
        "FileName": package.name,
        "SHA256": hashlib.sha256(content).hexdigest().upper(),
        "Size": len(content),
    }
    (folder / "releases.win.json").write_text(json.dumps({"Assets": [asset]}))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(Path(sys.argv[1]))
