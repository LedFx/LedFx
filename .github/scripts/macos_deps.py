"""Decide whether a dependency change needs the macOS CI jobs.

ci.yml's Plan job runs this on a pull request that changes pyproject.toml or
uv.lock and nothing else macOS-specific. It compares the base branch's copies
(the two paths given) with the PR's (the working directory) and prints
"true" when the change can reach a macOS install:

- a locked package with a platform wheel, or with no wheel at all (built from
  source on the macOS runner), was added, removed or changed;
- so was a locked package that asks for something on macOS only, as audio-hotplug
  asks for PyObjC: it has code that runs nowhere else;
- a dependency on a darwin marker was added, removed or changed;
- the lock's Python range, resolution markers or options moved, or a locked
  package comes from somewhere other than a registry or this project;
- pyproject.toml's dependencies or build settings changed but uv.lock did
  not, so CI would resolve afresh;
- either base file is unreadable.

Any other pure-Python (py3-none-any) bump prints "false": the Linux and Windows jobs
test it. The project's own version (the release PR) is ignored.
"""

import json
import sys
import tomllib

DEP_KEYS = ("dependencies", "optional-dependencies", "dev-dependencies")
META_KEYS = ("requires-dist", "requires-dev")


def load(path):
    with open(path, "rb") as f:
        return tomllib.load(f)


def pyproject_deps(doc):
    project = doc.get("project", {})
    return {
        "requires-python": project.get("requires-python"),
        "dependencies": project.get("dependencies"),
        "optional-dependencies": project.get("optional-dependencies"),
        "dependency-groups": doc.get("dependency-groups"),
        "build-system": doc.get("build-system"),
        "uv": doc.get("tool", {}).get("uv"),
    }


def canon(value):
    return json.dumps(value, sort_keys=True)


def edges(pkg):
    """Each dependency record of a locked package, as canonical JSON."""
    out = set()
    for key in DEP_KEYS:
        section = pkg.get(key, [])
        groups = section.values() if isinstance(section, dict) else [section]
        for deps in groups:
            out.update(canon(d) for d in deps)
    meta = pkg.get("metadata", {})
    for key in META_KEYS:
        section = meta.get(key, [])
        groups = section.values() if isinstance(section, dict) else [section]
        for deps in groups:
            out.update(canon(d) for d in deps)
    return out


def own(pkg):
    """The project itself (editable or virtual), whose version is ignored."""
    source = pkg.get("source", {})
    return "editable" in source or "virtual" in source


def native(pkg):
    """True when installing this package can differ on macOS."""
    if own(pkg):
        return False
    if "registry" not in pkg.get("source", {}):
        return True  # git, path or URL: nothing says it is pure
    wheels = pkg.get("wheels", [])
    if not wheels:
        return True  # sdist only: built on the runner
    return any(not w["url"].endswith("-none-any.whl") for w in wheels)


def has_macos_part(pkg):
    """True when this package depends on something that only macOS gets."""
    if own(pkg):
        return False
    on_macos, elsewhere = set(), set()
    for edge in edges(pkg):
        dep = json.loads(edge)
        macos_only = "sys_platform == 'darwin'" in dep.get("marker", "")
        (on_macos if macos_only else elsewhere).add(dep["name"])
    return bool(on_macos - elsewhere)


def unversioned(pkgs):
    return [
        {k: v for k, v in p.items() if k != "version"} if own(p) else p for p in pkgs
    ]


def by_name(lock):
    out = {}
    for pkg in lock.get("package", []):
        out.setdefault(pkg["name"], []).append(pkg)
    return out


def reasons(base_pyproject, base_lock):
    try:
        old_py, old_lock = load(base_pyproject), load(base_lock)
    except (OSError, tomllib.TOMLDecodeError) as e:
        yield f"base file unreadable: {e}"
        return
    new_py, new_lock = load("pyproject.toml"), load("uv.lock")

    if old_lock == new_lock:
        if pyproject_deps(old_py) != pyproject_deps(new_py):
            yield "pyproject.toml dependencies changed without uv.lock"
        return

    for key in sorted(set(old_lock) | set(new_lock)):
        ignored = key in ("package", "version", "revision", "manifest")
        if not ignored and old_lock.get(key) != new_lock.get(key):
            yield f"uv.lock {key} changed"

    old, new = by_name(old_lock), by_name(new_lock)
    is_native = {
        name for name, pkgs in (*old.items(), *new.items()) if any(map(native, pkgs))
    }
    for name in sorted(set(old) | set(new)):
        before, after = old.get(name, []), new.get(name, [])
        # The project's own version moves on every release PR.
        before, after = unversioned(before), unversioned(after)
        if sorted(map(canon, before)) == sorted(map(canon, after)):
            continue
        if name in is_native:
            yield f"{name}: platform-specific package changed"
            continue
        if any(map(has_macos_part, (*before, *after))):
            yield f"{name}: package with a macOS part changed"
            continue
        moved = set().union(*map(edges, before)) ^ set().union(*map(edges, after))
        for edge in sorted(moved):
            dep = json.loads(edge)
            if "darwin" in dep.get("marker", ""):
                yield f"{name}: darwin-only dependency on {dep['name']} changed"
            elif dep["name"] in is_native:
                yield f"{name}: dependency on {dep['name']} changed"


def main():
    found = list(dict.fromkeys(reasons(*sys.argv[1:3])))
    for line in found:
        print(line, file=sys.stderr)
    print("true" if found else "false")


if __name__ == "__main__":
    main()
