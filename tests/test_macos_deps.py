"""Which dependency changes run the macOS jobs (.github/scripts/macos_deps.py)."""

import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / ".github" / "scripts" / "macos_deps.py"


def package(name: str, version: str, wheel: str, *dependencies: str) -> str:
    url = f"https://files.example/{name}-{version}-{wheel}.whl"
    return f"""
[[package]]
name = "{name}"
version = "{version}"
source = {{ registry = "https://pypi.org/simple" }}
dependencies = [{", ".join(dependencies)}]
wheels = [{{ url = "{url}" }}]
"""


def needs_macos(tmp_path: Path, before: str, after: str) -> bool:
    """What the script answers for a PR that changes uv.lock from before to after."""
    base, head = tmp_path / "base", tmp_path / "head"
    for folder, lock in ((base, before), (head, after)):
        folder.mkdir()
        (folder / "pyproject.toml").write_text('[project]\nname = "ledfx"\n')
        (folder / "uv.lock").write_text(lock)
    answer = subprocess.run(
        [sys.executable, SCRIPT, base / "pyproject.toml", base / "uv.lock"],
        cwd=head,
        capture_output=True,
        text=True,
        check=True,
    )
    return {"true": True, "false": False}[answer.stdout.strip()]


ON_MACOS_ONLY = """{ name = "pyobjc", marker = "sys_platform == 'darwin'" }"""
ON_LINUX_ONLY = """{ name = "pyudev", marker = "sys_platform == 'linux'" }"""
# One dependency that is locked twice: another version on Intel Macs.
SPLIT = (
    """{ name = "cryptography", marker = "sys_platform == 'darwin'" }""",
    """{ name = "cryptography", marker = "sys_platform != 'darwin'" }""",
)


@pytest.mark.parametrize(
    ("wheel", "dependencies", "answer"),
    [
        ("py3-none-any", (), False),
        ("py3-none-any", (ON_LINUX_ONLY,), False),
        ("py3-none-any", SPLIT, False),
        ("py3-none-any", (ON_LINUX_ONLY, ON_MACOS_ONLY), True),
        ("cp314-cp314-macosx_11_0_arm64", (), True),
    ],
)
def test_a_new_version_runs_the_macos_jobs_if_macos_gets_its_own_code(
    tmp_path: Path, wheel: str, dependencies: tuple[str, ...], answer: bool
) -> None:
    before = package("watcher", "0.1.0", wheel, *dependencies)
    after = package("watcher", "0.2.0", wheel, *dependencies)
    assert needs_macos(tmp_path, before, after) is answer


def test_an_unchanged_package_with_a_macos_part_runs_none(tmp_path: Path) -> None:
    watcher = package("watcher", "0.1.0", "py3-none-any", ON_MACOS_ONLY)
    other = package("other", "1.0", "py3-none-any")
    newer = package("other", "1.1", "py3-none-any")
    assert needs_macos(tmp_path, watcher + other, watcher + newer) is False


def test_a_new_version_of_ledfx_itself_runs_none(tmp_path: Path) -> None:
    lock = (
        '[[package]]\nname = "ledfx"\nversion = "{}"\nsource = {{ editable = "." }}\n'
    )
    answer = needs_macos(tmp_path, lock.format("2.2.0"), lock.format("3.0.0"))
    assert answer is False
