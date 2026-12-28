"""Refuse a release tag on a commit that nobody merged.

Usage: python3 .github/scripts/release_commit.py TAG
In a checkout with the whole history. The commit of a tag has to be on main or on a
maintenance branch, release/*. Only a candidate, such as v3.0.0rc1, may be one step
beside them, with nothing changed but its version: release-please can't make those.

It guards against mistakes. A tag brings its own copy of this script, so it can't stop
somebody who may make tags: whoever approves the release has to look too.
"""

import re
import subprocess
import sys

CANDIDATE = re.compile(r"v([0-9]+\.[0-9]+\.[0-9]+rc[0-9]+)")
# The one place in each file that has LedFx's version
VERSION_IN = {
    "ledfx/consts.py": '\nPROJECT_VERSION = "{}"',
    "pyproject.toml": '\nversion = "{}"',
    "uv.lock": '\nname = "ledfx"\nversion = "{}"',
}


def git(*arguments: str) -> str:
    return subprocess.run(
        ["git", *arguments], capture_output=True, encoding="utf-8", check=True
    ).stdout


def version_of(commit: str) -> str:
    lines = re.findall(
        '^PROJECT_VERSION = "(.+?)"',
        git("show", f"{commit}:ledfx/consts.py"),
        re.MULTILINE,
    )
    if len(lines) != 1:
        sys.exit(f"ledfx/consts.py of {commit} doesn't have one version")
    return lines[0]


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
    for path, line in VERSION_IN.items():
        before, after = git("show", f"{base}:{path}"), git("show", f"{commit}:{path}")
        old, new = line.format(version_of(base)), line.format(candidate[1])
        if before.count(old) != 1 or after != before.replace(old, new):
            sys.exit(f"{tag} changes more in {path} than LedFx's version")
    print(f"{tag} is {base} with another version, and nothing else")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
