"""v2 colors: the built-in ones, and the user's own."""

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.partial import Partial
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.ids import ColorIdParam
from ledfx.api.v2.models.palette import (
    Color,
    ColorCreate,
    ColorUpdate,
    StoredEntry,
)
from ledfx.api.v2.models.usage import Usage
from ledfx.errors import ensure_writable

router = Router(tag="palette")


@router.get("/colors")
async def list_colors(ledfx: LedFxDep) -> list[Color]:
    """List the colors: the built-in ones first, then the user's own."""
    return [Color.of(entry) for entry in ledfx.palette.colors.entries()]


@router.post("/colors", status=201)
async def create_color(body: ColorCreate, ledfx: LedFxDep) -> Color:
    """Save a color.

    A name that another color has, a built-in one too, ignoring case and
    surrounding spaces, is a 409.
    """
    ensure_writable(ledfx)
    return Color.of(ledfx.palette.colors.create(body.name, body.value))


@router.get("/colors/{color_id}")
async def get_color(color_id: ColorIdParam, ledfx: LedFxDep) -> Color:
    """Get a color."""
    return Color.of(ledfx.palette.colors.get_or_raise(color_id))


@router.patch("/colors/{color_id}")
async def update_color(
    color_id: ColorIdParam, body: Partial[ColorUpdate], ledfx: LedFxDep
) -> Color:
    """Change the name or the value of a saved color.

    A new value shows at once on every light that uses the color. A new name
    another color has, ignoring case and surrounding spaces, is a 409. So is a
    change of a built-in color.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    colors = ledfx.palette.colors
    entry = colors.get_or_raise(color_id)
    update = body.apply(
        StoredEntry(name=entry.name, value=entry.value), view=StoredEntry
    )
    changed = {path[0] for path in body.changed}
    return Color.of(
        colors.update(
            color_id,
            name=update.name if "name" in changed else None,
            value=update.value if "value" in changed else None,
        )
    )


@router.delete("/colors/{color_id}", status=204)
async def delete_color(color_id: ColorIdParam, ledfx: LedFxDep) -> None:
    """Delete a saved color.

    409 while a light, a scene, a preset or a saved effect uses it, and for a
    built-in one. The answer says what uses it.
    """
    ensure_writable(ledfx)
    ledfx.palette.colors.delete(color_id)


@router.get("/colors/{color_id}/usage")
async def get_color_usage(color_id: ColorIdParam, ledfx: LedFxDep) -> Usage:
    """Get what uses a color.

    A new value changes all of it, and none of it lets the color be deleted. Only
    what holds the color's id counts, not a setting with the same value.
    """
    return Usage.of(ledfx.palette.colors.usage(color_id))
