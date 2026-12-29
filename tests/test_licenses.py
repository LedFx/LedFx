"""ledfx/licenses and installer/licenses.py: the licenses of the work of others."""

import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from installer.licenses import ROOT, PackedFile, license_datas
from ledfx import licenses as module
from ledfx.licenses import by_hand, licenses

Install = Callable[..., Path]


@pytest.fixture
def install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Install:
    """Installs a package with one module, which it returns. No others are there."""
    monkeypatch.setattr(sys, "path", [str(tmp_path)])

    def write(name: str, text: str | None = None, needs: tuple[str, ...] = ()) -> Path:
        about = tmp_path / f"{name}-1.2.dist-info"
        about.mkdir()
        said = ["Metadata-Version: 2.4", f"Name: {name}", "Version: 1.2"]
        said += ["License-Expression: MIT", *(f"Requires-Dist: {n}" for n in needs)]
        (about / "METADATA").write_text("\n".join(said) + "\n")
        files = [f"{name}.py", f"{about.name}/METADATA", f"{about.name}/RECORD"]
        if text is not None:
            (about / "LICENSE").write_text(text)
            files.append(f"{about.name}/LICENSE")
        (about / "RECORD").write_text("".join(f"{file},,\n" for file in files))
        file = tmp_path / f"{name}.py"
        file.touch()
        return file

    return write


@pytest.fixture(autouse=True)
def read_again() -> Iterator[None]:
    licenses.cache_clear()
    yield
    licenses.cache_clear()


def packed(file: Path, kind: str = "PYMODULE") -> PackedFile:
    return (file.name, str(file), kind)


def test_everything_in_this_ledfx_has_a_text() -> None:
    """If a new dependency has none, ledfx/licenses/__init__.py says what to do."""
    found = licenses()

    assert [each.name for each in found.values() if not each.text] == []
    assert {"aiohttp", "numpy", "portaudio", "scalar"} <= set(found)
    assert not {"ledfx", "pytest", "libx11"} & set(found)
    assert all(each.url.startswith("https://") for each in found.values())
    assert list(found) == [each.id for each in found.values()]


def test_only_what_ledfx_needs_is_listed(install: Install) -> None:
    install("ledfx", "Ours.", needs=("needed", 'other; sys_platform == "none"'))
    install("needed", "Take it.", needs=("Needed_Too",))
    install("needed_too", "Take it too.")
    install("other", "Not on this system.")
    install("beside", "Nobody asked for it.")

    found = licenses()

    assert {"needed", "needed-too"} <= set(found)
    assert not {"ledfx", "other", "beside"} & set(found)
    assert found["needed"] == module.License(
        id="needed",
        name="needed",
        version="1.2",
        license="MIT",
        url="https://pypi.org/project/needed/1.2/",
        text="Take it.",
    )


def test_a_text_by_hand_stands_in_for_one_that_the_wheel_lacks(
    install: Install,
) -> None:
    install("ledfx", needs=("pyserial", "brand_new"))
    install("pyserial")
    install("brand_new")

    found = licenses()

    assert "Chris Liechti" in (found["pyserial"].text or "")
    assert found["brand-new"].text is None


def test_an_app_lists_all_that_is_packed(
    install: Install, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install("ledfx", "Ours.")
    install("pyinstaller", "It starts the app.")
    (tmp_path / "libcrypto-3.dll").touch()
    monkeypatch.setattr(module, "currently_frozen", lambda: True)
    monkeypatch.setattr(module, "LEDFX_FOLDER", tmp_path / "ledfx")
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "executable", str(tmp_path / "LedFx.exe"))

    assert set(licenses()) == {"pyinstaller", "python"}


def test_each_text_by_hand_says_what_it_is_for_and_where_it_is_from() -> None:
    for each in by_hand():
        assert each.license.name
        assert each.license.license, each.license.name
        assert each.license.url.startswith("https://"), each.license.name
        assert bool(each.package) != bool(each.files), each.license.name
        assert len(each.license.text or "") > 500, each.license.name


def test_an_app_gets_what_its_packages_say_of_themselves(
    install: Install, tmp_path: Path
) -> None:
    there = install("there", "Take it.")
    install("left_out", "Not in the app.")

    datas = license_datas([packed(there)])

    names = ("METADATA", "RECORD", "LICENSE")
    folder = Path("there-1.2.dist-info")
    assert datas == [
        (str(folder / name), str(tmp_path / folder / name), "DATA") for name in names
    ]
    assert license_datas([packed(there), *datas]) == []


def test_the_build_ends_with_the_names_of_what_has_no_text(install: Install) -> None:
    library = Path(sys.base_prefix, "lib", "libnew.dylib")
    with pytest.raises(SystemExit) as ended:
        license_datas([packed(install("brand_new")), packed(library, "BINARY")])

    said = str(ended.value)
    assert "- the package brand_new, from " in said
    assert "- the library libnew.dylib, from " in said
    assert "add it as a file in ledfx/licenses" in said


def test_the_build_knows_ledfxs_files_pythons_and_those_with_a_text() -> None:
    assert not license_datas(
        [
            packed(Path(sys.base_prefix, "lib", "json.py")),
            packed(ROOT / "ledfx" / "core.py"),
            packed(ROOT / "ledfx_assets" / "tray.png", "DATA"),
            packed(Path("/usr/lib/libportaudio.2.dylib"), "BINARY"),
        ]
    )
