"""v2 models of the work of others in LedFx, and its licenses."""

from typing import Self

from pydantic import BaseModel, ConfigDict, Field
from typing_extensions import override

from ledfx.licenses import License as LicenseOfOthers


class License(BaseModel):
    """Something by others that is part of this LedFx, such as a Python package."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(description="Lower case, without spaces or slashes")
    name: str
    version: str | None = Field(description="null when LedFx doesn't know it")
    license: str | None = Field(
        description="Its short name, as its author wrote it, such as MIT or BSD "
        "License. null when they didn't"
    )
    url: str = Field(description="Where it is from. Always https")
    has_text: bool = Field(
        description="Whether GET /licenses/{license_id} has the text"
    )

    @classmethod
    def of(cls, license: LicenseOfOthers) -> Self:
        return cls(
            id=license.id,
            name=license.name,
            version=license.version,
            license=license.license,
            url=license.url,
            has_text=license.text is not None,
        )


class LicenseWithText(License):
    """The same, with the whole text."""

    text: str | None = Field(
        description="Plain text, which can be longer than 100 kB. null when has_text "
        "is false"
    )

    @classmethod
    @override
    def of(cls, license: LicenseOfOthers) -> Self:
        listed = License.of(license).model_dump()
        return cls.model_validate({**listed, "text": license.text})
