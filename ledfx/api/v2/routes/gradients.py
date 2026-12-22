"""v2 gradients: the built-in ones, and the user's own."""

from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.partial import Partial
from ledfx.api.v2.core.router import Router
from ledfx.api.v2.models.ids import GradientIdParam
from ledfx.api.v2.models.palette import (
    Gradient,
    GradientCreate,
    GradientUpdate,
    StoredEntry,
)
from ledfx.api.v2.models.usage import Usage
from ledfx.errors import ensure_writable

router = Router(tag="palette")


@router.get("/gradients")
async def list_gradients(ledfx: LedFxDep) -> list[Gradient]:
    """List the gradients: the built-in ones first, then the user's own."""
    return [Gradient.of(entry) for entry in ledfx.palette.gradients.entries()]


@router.post("/gradients", status=201)
async def create_gradient(body: GradientCreate, ledfx: LedFxDep) -> Gradient:
    """Save a gradient.

    A name that another gradient has, a built-in one too, ignoring case and
    surrounding spaces, is a 409.
    """
    ensure_writable(ledfx)
    return Gradient.of(ledfx.palette.gradients.create(body.name, body.value))


@router.get("/gradients/{gradient_id}")
async def get_gradient(gradient_id: GradientIdParam, ledfx: LedFxDep) -> Gradient:
    """Get a gradient."""
    return Gradient.of(ledfx.palette.gradients.get_or_raise(gradient_id))


@router.patch("/gradients/{gradient_id}")
async def update_gradient(
    gradient_id: GradientIdParam, body: Partial[GradientUpdate], ledfx: LedFxDep
) -> Gradient:
    """Change the name or the value of a saved gradient.

    A new value shows at once on every light that uses the gradient. A new name
    another gradient has, ignoring case and surrounding spaces, is a 409. So is a
    change of a built-in gradient.
    """
    ensure_writable(ledfx)  # safe mode answers before a 404 or a 422
    gradients = ledfx.palette.gradients
    entry = gradients.get_or_raise(gradient_id)
    update = body.apply(
        StoredEntry(name=entry.name, value=entry.value), view=StoredEntry
    )
    changed = {path[0] for path in body.changed}
    return Gradient.of(
        gradients.update(
            gradient_id,
            name=update.name if "name" in changed else None,
            value=update.value if "value" in changed else None,
        )
    )


@router.delete("/gradients/{gradient_id}", status=204)
async def delete_gradient(gradient_id: GradientIdParam, ledfx: LedFxDep) -> None:
    """Delete a saved gradient.

    409 while a light, a scene, a preset or a saved effect uses it, and for a
    built-in one. The answer says what uses it.
    """
    ensure_writable(ledfx)
    ledfx.palette.gradients.delete(gradient_id)


@router.get("/gradients/{gradient_id}/usage")
async def get_gradient_usage(gradient_id: GradientIdParam, ledfx: LedFxDep) -> Usage:
    """Get what uses a gradient.

    A new value changes all of it, and none of it lets the gradient be deleted. Only
    what holds the gradient's id counts, not a setting with the same value.
    """
    return Usage.of(ledfx.palette.gradients.usage(gradient_id))
