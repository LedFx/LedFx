"""The tables of websocket messages in docs/api_v2.md, from the AsyncAPI
document.

After a change, write them again:
    uv run python -m tests.api_v2.live_message_tables
"""

from ledfx.api.v2.core.registry import build_standalone_asyncapi
from ledfx.configuration.jsonshape import as_dict, as_list
from tests.api_v2.docs_sections import DOC, with_section

START = (
    "<!-- websocket messages: start."
    " Written by python -m tests.api_v2.live_message_tables -->"
)
END = "<!-- websocket messages: end -->"
EVERY_MESSAGE_HAS = {"type", "id"}


def tables() -> str:
    """What a client can send, and what LedFx sends."""
    document = build_standalone_asyncapi()
    components = as_dict(document["components"])
    messages = as_dict(components["messages"])
    schemas = as_dict(components["schemas"])
    operations = as_dict(document["operations"])

    def named(operation: object) -> list[str]:
        """The messages of an operation, as keys of messages."""
        refs = as_list(as_dict(operation).get("messages"))
        return [str(as_dict(ref)["$ref"]).rpartition("/")[2] for ref in refs]

    def type_of(message: str) -> str:
        return f"`{as_dict(messages[message])['name']}`"

    def fields(message: str) -> str:
        if message not in schemas:
            return "binary"
        names = [
            f"`{name}`"
            for name in as_dict(as_dict(schemas[message])["properties"])
            if name not in EVERY_MESSAGE_HAS
        ]
        return ", ".join(names) or "-"

    def row(message: str, *more: str) -> str:
        summary = str(as_dict(messages[message])["summary"])
        cells = [type_of(message), fields(message), summary, *more]
        return f"| {' | '.join(cells)} |"

    from_client: list[str] = []
    received: set[str] = set()
    for name, operation in sorted(operations.items()):
        if as_dict(operation)["action"] != "receive":
            continue
        if name.endswith(".takes"):
            streamed = named(operation)
            received.update(streamed)
            from_client.extend(row(message, "-") for message in streamed)
            continue
        [message] = named(operation)
        received.add(message)
        later = [type_of(sent) for sent in named(operations.get(f"{name}.sends"))]
        from_client.append(row(message, ", ".join(later) or "-"))
    from_ledfx = [
        row(message)
        for message in sorted(messages, key=type_of)
        if message not in received
    ]
    return "\n".join(
        [
            "| Client message | Fields | What it does | LedFx sends later |",
            "|---|---|---|---|",
            *from_client,
            "",
            "| LedFx message | Fields | What it says |",
            "|---|---|---|",
            *from_ledfx,
        ]
    )


def with_tables(doc: str) -> str:
    """doc with the text between the markers replaced by today's tables."""
    return with_section(doc, START, END, tables())


if __name__ == "__main__":
    DOC.write_text(with_tables(DOC.read_text(encoding="utf-8")), encoding="utf-8")
