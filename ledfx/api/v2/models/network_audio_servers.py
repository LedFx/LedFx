"""What the v2 models of the Sendspin and the Snapcast servers share."""

from typing import Annotated

from pydantic import Field

ServerIdParam = Annotated[str, Field(min_length=1, max_length=128)]
ServerName = Annotated[str, Field(min_length=1, max_length=128)]
ClientName = Annotated[
    str,
    Field(min_length=1, max_length=128, description="What the server calls this LedFx"),
]
