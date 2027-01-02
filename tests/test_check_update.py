"""From which LedFx .github/scripts/check_update.py updates. The check itself needs an
installed LedFx, so it only runs in the job update-windows."""

import importlib.util
import io
import json
import zipfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / ".github" / "scripts" / "check_update.py"
_spec = importlib.util.spec_from_file_location("check_update", SCRIPT)
assert _spec is not None
assert _spec.loader is not None
check_update = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_update)


def release(version: str, *, updates: bool = True, draft: bool = False) -> object:
    files = [f"LedFx-{version}-win-x64-setup.zip"]
    if updates:
        files.append(f"LedFx-{version}-update.json")
    return {
        "tag_name": f"v{version}",
        "draft": draft,
        "assets": [{"name": name} for name in files],
    }


OLD = [release("2.2.1", updates=False), release("2.2.0", updates=False)]


@pytest.mark.parametrize(
    ("version", "releases", "chosen"),
    [
        pytest.param("3.0.0rc1", OLD, None, id="none can update itself"),
        pytest.param("3.0.0rc2", [release("3.0.0rc1"), *OLD], "3.0.0rc1", id="rc1"),
        pytest.param(
            "3.0.0",
            [release("3.0.0rc9"), release("3.0.0rc10"), *OLD],
            "3.0.0rc10",
            id="the last candidate",
        ),
        pytest.param(
            "3.0.1",
            [release("3.1.0"), release("3.0.1"), release("3.0.0")],
            "3.0.0",
            id="only older ones",
        ),
        pytest.param(
            "3.0.1",
            [release("3.0.1", draft=True), release("3.0.0")],
            "3.0.0",
            id="draft",
        ),
        pytest.param("3.0.0", [release("2.9.0", draft=True)], None, id="only a draft"),
        pytest.param("3.1.0-dev0", [release("3.0.0")], None, id="to a dev version"),
    ],
)
def test_the_update_starts_from_the_newest_release_before_it(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    version: str,
    releases: list[object],
    chosen: str | None,
) -> None:
    def gh(*args: str) -> str:
        if args[0] == "api":
            return json.dumps(releases)
        name = args[args.index("--pattern") + 1]
        setup = name.replace("-win-x64-setup.zip", "-setup.exe")
        content = io.BytesIO()
        with zipfile.ZipFile(content, "w") as files:
            files.writestr(setup, args[2])
        Path(args[args.index("--dir") + 1], name).write_bytes(content.getvalue())
        return ""

    monkeypatch.setattr(check_update, "gh", gh)
    setup = check_update.published_setup(version, tmp_path)
    if chosen is None:
        assert setup is None
    else:
        assert setup == tmp_path / f"LedFx-{chosen}-setup.exe"
        assert setup.read_text() == f"v{chosen}"


@pytest.mark.parametrize("folder", ["", "updates"])
def test_the_older_ledfx_can_have_its_source_file_elsewhere(
    tmp_path: Path, folder: str
) -> None:
    source = tmp_path / "_internal" / "ledfx" / folder / "update_source.json"
    source.parent.mkdir(parents=True)
    source.touch()
    assert check_update.source_file(tmp_path) == source
