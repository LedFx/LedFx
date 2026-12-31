"""tools/generated_files.py writes what is made from the code, and autofix.yml runs it on
pull requests from forks."""

import copy
import importlib.util
import re
import sys
from pathlib import Path

import pytest
import yaml
from pydantic.json_schema import JsonSchemaValue

from tests.configuration.model_schema import with_v2_renewed

ROOT = Path(__file__).parents[1]
_spec = importlib.util.spec_from_file_location(
    "generated_files", ROOT / "tools" / "generated_files.py"
)
assert _spec and _spec.loader
generated_files = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(generated_files)


def test_the_types_come_after_the_documents_they_are_made_from() -> None:
    steps = [" ".join(command) for command, _ in generated_files.STEPS]
    [types] = [at for at, step in enumerate(steps) if "api:pull" in step]
    documents = [at for at, step in enumerate(steps) if "openapi/" in step]
    assert len(documents) == 2
    assert max(documents) < types


def test_nothing_records_anew_what_v1_answers() -> None:
    steps = str(generated_files.STEPS)
    assert "golden" not in steps.lower()
    assert "legacy" not in steps
    # And the list of old type errors can only get shorter.
    assert "--prune-baseline" in steps
    assert "--update-baseline" not in steps


def test_one_step_that_fails_leaves_out_no_other(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write = "import pathlib; pathlib.Path('written').touch()"
    steps = [
        ([sys.executable, "-c", "raise SystemExit(3)"], tmp_path),
        (["ledfx-has-no-such-program"], tmp_path),
        ([sys.executable, "-c", write], tmp_path),
    ]
    monkeypatch.setattr(generated_files, "STEPS", steps)
    assert generated_files.main() == 1
    assert (tmp_path / "written").exists()
    raised, missing = capsys.readouterr().out.splitlines()[-2:]
    assert "SystemExit(3)" in raised
    assert "ledfx-has-no-such-program" in missing

    monkeypatch.setattr(generated_files, "STEPS", steps[2:])
    assert generated_files.main() == 0


def test_only_what_v2_alone_shows_is_renewed_in_the_models() -> None:
    def plugin(help_: str, maximum: int) -> JsonSchemaValue:
        speed = {"maximum": maximum, "x-ledfx-v2": {"description": help_}}
        return {"properties": {"speed": speed, "blur": {"type": "number"}}}

    recorded = {
        "help": plugin("Old", 10),
        "limit": plugin("Old", 10),
        "order": plugin("Old", 10),
        "not here": plugin("Old", 10),
    }
    turned = copy.deepcopy(plugin("New", 10))
    turned["properties"] = dict(reversed(turned["properties"].items()))
    current = {
        "help": plugin("New", 10),
        "limit": plugin("New", 9),
        "order": turned,
        "new": plugin("New", 10),
    }
    assert with_v2_renewed(recorded, current) == recorded | {"help": plugin("New", 10)}


def test_a_forks_code_gets_nothing_to_take() -> None:
    text = (ROOT / ".github" / "workflows" / "autofix.yml").read_text("utf-8")
    config = yaml.load(text, Loader=yaml.BaseLoader)
    assert config["name"] == "autofix.ci"
    assert list(config["on"]) == ["pull_request"]
    assert config["permissions"] == {"contents": "read"}
    [job] = config["jobs"].values()
    assert "permissions" not in job
    assert "secrets" not in text
    steps = {step.get("uses", "").split("@")[0]: step for step in job["steps"]}
    assert steps["actions/checkout"]["with"]["persist-credentials"] == "false"
    assert steps["astral-sh/setup-uv"]["with"]["enable-cache"] == "false"
    assert "autofix-ci/action" in steps

    # The token is gone by the time that the PR's own code runs.
    with_token = [at for at, step in enumerate(job["steps"]) if "GH_TOKEN" in str(step)]
    runs_the_prs = [
        at
        for at, step in enumerate(job["steps"])
        if re.search("prek run|generated_files", step.get("run", ""))
    ]
    assert len(runs_the_prs) == 3
    assert max(with_token) < min(runs_the_prs)


@pytest.mark.parametrize(
    ("name", "touched"),
    [
        ("ledfx/effects/strobe.py", True),
        ("ledfx/translations/de.json", True),
        ("tests/test_ids.py", True),
        ("openapi/ledfx-v2.json", True),
        ("ui/api/schemas.json", True),
        ("ui/src/lib/api/generated/v2.d.ts", True),
        ("ui/src/pages/Lights.svelte", False),
        ("docs/index.rst", False),
        ("README.md", False),
        ("ledfx_assets/discord.png", False),
        (".github/workflows/ci.yml", False),
    ],
)
def test_autofix_stays_short_for_the_others(name: str, touched: bool) -> None:
    text = (ROOT / ".github" / "workflows" / "autofix.yml").read_text("utf-8")
    [pattern] = re.findall(r"grep -E '(.+)' <<<", text)
    assert (
        bool(re.fullmatch(pattern.removeprefix("^").removesuffix("$"), name)) == touched
    )
