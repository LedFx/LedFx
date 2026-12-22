"""The parts of docs/api_v2.md that are written from the code."""

from pathlib import Path

DOC = Path(__file__).resolve().parents[2] / "docs" / "api_v2.md"


def with_section(doc: str, start: str, end: str, text: str) -> str:
    """doc with what stands between the markers start and end replaced by text."""
    before, rest = doc.split(start)
    _old, after = rest.split(end)
    return f"{before}{start}\n\n{text}\n\n{end}{after}"
