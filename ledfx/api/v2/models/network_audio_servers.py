"""What the v2 models of the Sendspin and the Snapcast servers share."""

from typing import Annotated

from pydantic import Field

ServerIdParam = Annotated[str, Field(min_length=1, max_length=128)]
ServerName = Annotated[
    str,
    Field(
        min_length=1,
        max_length=128,
        title="Name",
        description="What you call the server. Its id is made from it and stays the same.",
    ),
]
ClientName = Annotated[
    str,
    Field(
        min_length=1,
        max_length=128,
        title="LedFx's name there",
        description="What the server calls this LedFx",
    ),
]
