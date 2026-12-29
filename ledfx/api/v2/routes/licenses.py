"""v2: the work of others in LedFx, and its licenses."""

import asyncio

from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.ids import LicenseIdParam
from ledfx.api.v2.models.licenses import License, LicenseWithText
from ledfx.errors import NotFound
from ledfx.licenses import licenses

router = Router(tag="licenses")


@router.get("/licenses")
async def list_licenses() -> list[License]:
    """List the work of others in this LedFx, with its licenses, by name.

    These are Python packages, libraries, fonts and pictures. What is in the web page
    alone isn't among them. The list doesn't change while LedFx runs, and can be another
    on another computer.
    """
    return [License.of(each) for each in (await asyncio.to_thread(licenses)).values()]


@router.get("/licenses/{license_id}")
async def get_license(license_id: LicenseIdParam) -> LicenseWithText:
    """Get one of them with the text of its license."""
    found = (await asyncio.to_thread(licenses)).get(license_id)
    if found is None:
        raise NotFound("License", license_id)
    return LicenseWithText.of(found)
