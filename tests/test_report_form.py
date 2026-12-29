"""The form for a report on GitHub: .github/ISSUE_TEMPLATE/bug_report.yml. LedFx's page opens it with
some fields filled in, and a released version goes on doing so."""

from pathlib import Path

import yaml

FORM = Path(__file__).parents[1] / ".github" / "ISSUE_TEMPLATE" / "bug_report.yml"


def test_the_names_that_released_versions_use_stay():
    fields = {
        field["id"]: field
        for field in yaml.safe_load(FORM.read_text(encoding="utf-8"))["body"]
        if "id" in field
    }
    # A link can fill in a line of text, whatever it says. A list takes only what is in it.
    for name in ("version", "system", "install"):
        assert fields[name]["type"] == "input"
    assert {"lights", "log"} <= fields.keys()
    # Somebody whose LedFx doesn't start can't look up the others.
    required = {
        name
        for name, field in fields.items()
        if field.get("validations", {}).get("required")
    }
    assert required == {"steps", "happened"}
