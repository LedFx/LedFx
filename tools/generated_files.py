"""Write the files that are made from LedFx's code: the API's documents, the catalogue
of texts, the web page's types and schemas, the texts in the snapshot of the plugins'
models, and pyrefly's list of old errors, which only gets shorter.

Usage, on Linux or in WSL, with Node.js for the web page's files:
    uv run --locked --python 3.12 --all-extras --dev python tools/generated_files.py

autofix.yml runs this on pull requests from forks and commits the result. What tests/
records of API v1 isn't written here. It proves that v1 stays the same, so a person
has to look at a change of it.
"""

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "ui"
PYTHON = sys.executable
STEPS: list[tuple[list[str], Path]] = [
    ([PYTHON, "-m", "ledfx", "--dump-openapi", "openapi/ledfx-v2.json"], ROOT),
    (
        [PYTHON, "-m", "ledfx", "--dump-asyncapi", "openapi/ledfx-v2-asyncapi.json"],
        ROOT,
    ),
    ([PYTHON, "-m", "tests.api_v2.live_message_tables"], ROOT),
    ([PYTHON, "-m", "tests.catalogue"], ROOT),
    ([PYTHON, "-m", "tests.configuration.model_schema"], ROOT),
    # In an environment of its own, as the lint job has it: with the extras installed
    # pyrefly finds other errors.
    (
        [
            *("uv", "run", "--isolated", "--locked", "--python", "3.12"),
            *("--group", "dev", "python", "tools/pyrefly_check.py", "--prune-baseline"),
        ],
        ROOT,
    ),
    # After the documents: the types are made from them.
    (["npm", "ci", "--no-audit", "--no-fund"], UI),
    (["npm", "run", "api:pull"], UI),
]


def main() -> int:
    """Go through all steps, also after one that fails: a mistake in the code
    shouldn't keep the other files old."""
    failed: list[str] = []
    for command, folder in STEPS:
        name = " ".join(command).replace(PYTHON, "python")
        if command[:2] == ["npm", "ci"] and (UI / "node_modules").exists():
            continue
        print(f"> {name}", flush=True)
        started = time.monotonic()
        try:
            code = subprocess.run(command, cwd=folder, check=False).returncode
        except FileNotFoundError:
            print(f"{command[0]} isn't installed")
            code = 127
        print(f"  {time.monotonic() - started:.0f} s", flush=True)
        if code:
            failed.append(name)
    if failed:
        print("These failed:", *failed, sep="\n  ")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
