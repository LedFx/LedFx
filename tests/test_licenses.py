"""ledfx/licenses and installer/licenses.py: the licenses of the work of others."""

import sys
from collections.abc import Callable, Iterator
from fnmatch import fnmatch
from pathlib import Path

import pytest

from installer.licenses import ROOT, PackedFile, license_datas
from ledfx import licenses as module
from ledfx.licenses import by_hand, licenses

Install = Callable[..., Path]

# The fonts, pictures and films that LedFx's own people made. Those of others have a
# file in ledfx/licenses.
LEDFXS_OWN = {
    "installer/icons/install_icon.ico",
    "installer/icons/install_icon.png",
    "installer/icons/setup-*.png",
    "ledfx_assets/animated.gif",
    "ledfx_assets/animated.mp4",
    "ledfx_assets/animated_frames/Synfig Animation *.png",
    "ledfx_assets/banner.png",
    "ledfx_assets/banner.xcf",
    "ledfx_assets/demo_setup.png",
    "ledfx_assets/discord.gif",
    "ledfx_assets/discord.ico",
    "ledfx_assets/discord.mp4",
    "ledfx_assets/discord.png",
    "ledfx_assets/discord_small.gif",
    "ledfx_assets/discord_square.png",
    "ledfx_assets/favicon.ico",
    "ledfx_assets/fonts/Blade-5x8.ttf",
    "ledfx_assets/fx_black.png",
    "ledfx_assets/fx_white.png",
    # tools/draw_pictures.py draws these.
    "ledfx_assets/gifs/dancer.webp",
    "ledfx_assets/gifs/disc.webp",
    "ledfx_assets/gifs/fireworks.webp",
    "ledfx_assets/gifs/flame.webp",
    "ledfx_assets/gifs/heart.webp",
    "ledfx_assets/gifs/moonrise.webp",
    "ledfx_assets/gifs/rain.webp",
    "ledfx_assets/gifs/test-pattern.png",
    "ledfx_assets/gifs/waves.webp",
    "ledfx_assets/icon_source.xcf",
    "ledfx_assets/insta.png",
    "ledfx_assets/ios/apple-touch-icon.png",
    "ledfx_assets/ios/apple-touch-startup-image.png",
    "ledfx_assets/ios/square-120.png",
    "ledfx_assets/ios/square-152.png",
    "ledfx_assets/ios/square-167.png",
    "ledfx_assets/ios/square-180.png",
    "ledfx_assets/logo.icns",
    "ledfx_assets/logo_path.svg",
    "ledfx_assets/palette.png",
    "ledfx_assets/ring.png",
    "ledfx_assets/tray.png",
}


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


def test_each_font_and_picture_is_ledfxs_own_or_has_a_license() -> None:
    files = {
        path.relative_to(ROOT).as_posix()
        for folder in ("ledfx_assets", "installer/icons")
        for path in (ROOT / folder).rglob("*")
        if path.suffix not in ("", ".py", ".pyc")
    }
    own = {file for file in files if any(fnmatch(file, each) for each in LEDFXS_OWN)}
    of_others = {
        file for file in files if any(each.is_of(Path(file).name) for each in by_hand())
    }

    unknown = sorted(files - own - of_others)
    assert not unknown, (
        f"Nothing says who made {', '.join(unknown)}. If somebody else did, their "
        "license has to let LedFx pass it on: add a file with its text to "
        "ledfx/licenses, as ledfx/licenses/__init__.py says. If it was made for LedFx, "
        "add it to LEDFXS_OWN in tests/test_licenses.py. If you don't know, leave it out."
    )
    gone = [each for each in LEDFXS_OWN if not any(fnmatch(f, each) for f in files)]
    assert not gone, "take them out of LEDFXS_OWN"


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


def in_folder(module: Path, folder: str) -> None:
    """Moves the module of a package into a folder."""
    record = module.with_name(f"{module.stem}-1.2.dist-info") / "RECORD"
    files = record.read_text().replace(module.name, f"{folder}/{module.name}")
    record.write_text(files)
    module.with_name(folder).mkdir(exist_ok=True)
    module.rename(module.with_name(folder) / module.name)


def test_a_file_that_a_package_wrote_into_its_own_folder_is_the_packages(
    install: Install, tmp_path: Path
) -> None:
    in_folder(install("comtypes", "Take it."), "comtypes")
    written = tmp_path / "comtypes" / "gen" / "new.py"

    datas = license_datas([packed(written)])

    assert "comtypes-1.2.dist-info" in {Path(to).parent.name for to, _, _ in datas}


def test_a_file_in_the_folder_of_a_package_without_a_text_ends_the_build(
    install: Install, tmp_path: Path
) -> None:
    in_folder(install("brand_new"), "brand_new")

    with pytest.raises(SystemExit, match="- the package brand_new, from "):
        license_datas([packed(tmp_path / "brand_new" / "new.py")])


@pytest.mark.parametrize(
    ("place", "kind"),
    [
        pytest.param("new.py", "PYMODULE", id="outside every package"),
        pytest.param("shared/new.py", "PYMODULE", id="in a folder of two packages"),
        pytest.param("alone/new.dll", "BINARY", id="a library"),
    ],
)
def test_other_files_that_no_package_lists_end_the_build(
    install: Install, tmp_path: Path, place: str, kind: str
) -> None:
    in_folder(install("one", "Take it."), "shared")
    in_folder(install("two", "Take it too."), "shared")
    in_folder(install("three", "And this."), "alone")

    with pytest.raises(SystemExit, match=r"- the library new\.(py|dll), from "):
        license_datas([packed(tmp_path / place, kind)])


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
