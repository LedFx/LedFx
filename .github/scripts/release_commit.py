"""Refuse a release tag on a commit that nobody merged.

Usage: python3 .github/scripts/release_commit.py TAG
       python3 .github/scripts/release_commit.py --write VERSION

In a checkout with the whole history. The commit of a tag has to be on main or on a
maintenance branch, release/*. Only a candidate, such as v3.0.0rc1, may be one step
beside them, with nothing changed but its version: release-please can't make those.

It guards against mistakes. A tag brings its own copy of this script, so it can't stop
somebody who may make tags: whoever approves the release has to look too.

--write puts a version into the files that have it, such as 3.0.0rc1 for a candidate, or
3.1.0-dev0 for what comes after 3.0. Of 3.1.0.dev0, release-please would leave the end
behind in ledfx/consts.py.
"""

import re
import subprocess
import sys
from pathlib import Path

CANDIDATE = re.compile(r"v([0-9]+\.[0-9]+\.[0-9]+rc[0-9]+)")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(rc[0-9]+|-dev0)?")
# The one place in each file that has LedFx's version. uv may write it in another way
# into uv.lock: 3.1.0.dev0 for 3.1.0-dev0.
VERSION_IN = {
    "ledfx/consts.py": r'(\nPROJECT_VERSION = ")[^"]+',
    "pyproject.toml": r'(\nversion = ")[^"]+',
    "uv.lock": r'(\nname = "ledfx"\nversion = ")[^"]+',
}


def git(*arguments: str) -> str:
    return subprocess.run(
        ["git", *arguments], capture_output=True, encoding="utf-8", check=True
    ).stdout


def main(tag: str) -> None:
    commit = git("rev-parse", f"refs/tags/{tag}^{{commit}}").strip()
    if git(
        *("for-each-ref", "--contains", commit),
        *("refs/remotes/origin/main", "refs/remotes/origin/release/"),
    ):
        print(f"{tag} is on main or on a maintenance branch")
        return
    candidate = CANDIDATE.fullmatch(tag)
    if candidate is None:
        sys.exit(f"{tag} is neither on main nor on a maintenance branch")
    branches = git(
        *("for-each-ref", "--format=%(refname)"),
        *("refs/remotes/origin/main", "refs/remotes/origin/release/"),
    ).split()
    # Where the candidate left its branch: the nearest commit that was merged
    base = min(
        (git("merge-base", branch, commit).strip() for branch in branches),
        key=lambda merged: int(git("rev-list", "--count", f"{merged}..{commit}")),
    )
    changed = set(git("diff", "--name-only", "--no-renames", base, commit).split("\n"))
    if changed - {""} != VERSION_IN.keys():
        sys.exit(
            f"{tag} may change only {', '.join(VERSION_IN)}, but changes {changed}"
        )
    # What isn't in the content: a file that is executable now, or a link
    if modes := git("diff", "--summary", base, commit):
        sys.exit(f"{tag} may change only the version, but there is a{modes}")
    for path, version in VERSION_IN.items():
        before, after = git("show", f"{base}:{path}"), git("show", f"{commit}:{path}")
        wanted, places = re.subn(version, rf"\g<1>{candidate[1]}", before)
        if places != 1 or after != wanted:
            sys.exit(f"{tag} changes more in {path} than LedFx's version")
    print(f"{tag} is {base} with another version, and nothing else")


def write(version: str) -> None:
    if not VERSION.fullmatch(version):
        sys.exit(f"{version!r} is not a version such as 3.0.0, 3.0.0rc1 or 3.1.0-dev0")
    for name, place in VERSION_IN.items():
        path = Path(name)
        there = version.replace("-dev", ".dev") if name == "uv.lock" else version
        text = re.sub(place, rf"\g<1>{there}", path.read_text("utf-8"))
        path.write_text(text, "utf-8", newline="\n")


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["--write", version]:
            write(version)
        case [tag]:
            main(tag)
        case _:
            sys.exit(__doc__)
