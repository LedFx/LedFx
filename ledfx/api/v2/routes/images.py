"""v2 pictures: the user's assets and the built-in ones, a picture and what is made
of it, and the cache of pictures from the web."""

import asyncio
from typing import Annotated, Literal

from aiohttp import web
from pydantic import Field

from ledfx import assets, images
from ledfx.api.v2.core.binding import LedFxDep
from ledfx.api.v2.core.router import Binary, Router
from ledfx.api.v2.models.images import (
    AcceptedTypes,
    Asset,
    AssetPath,
    AssetUpload,
    CachedPicture,
    ImageCacheState,
    PictureColors,
    PictureFrames,
    PictureSrc,
    PictureUrl,
    PictureVersion,
    RefreshPicture,
    SizePx,
)
from ledfx.api.v2.models.usage import Usage
from ledfx.errors import NotFound, NotReady
from ledfx.utilities.security_utils import ALLOWED_IMAGE_EXTENSIONS, MAX_IMAGE_FRAMES

router = Router(tag="images")


@router.get("/assets")
async def list_assets(
    ledfx: LedFxDep, source: assets.AssetSource | None = None
) -> list[Asset]:
    """List the pictures LedFx has: the user's, then the built-in ones.

    With source only those. A picture's colors are not in the list: read them
    with /images/gradients. Nor is the cover of the track that plays, which GET
    /now-playing has.
    """
    sources: tuple[assets.AssetSource, ...] = ("user", "builtin")
    return [
        Asset.of(listed, asset)
        for listed in sources
        if source in (None, listed)
        for asset in await ledfx.asset_work.decode(
            assets.describe_assets, ledfx.config_dir, listed
        )
    ]


@router.get("/assets/accepted-types")
async def get_accepted_types() -> AcceptedTypes:
    """Get what POST /assets takes, for a file picker."""
    return AcceptedTypes(
        extensions=sorted(ALLOWED_IMAGE_EXTENSIONS),
        max_size_bytes=assets.DEFAULT_MAX_ASSET_SIZE_BYTES,
    )


@router.post("/assets", status=201)
async def create_asset(body: AssetUpload, ledfx: LedFxDep) -> Asset:
    """Store a picture in the user's assets.

    It is a PNG, JPEG, GIF, WebP, BMP, TIFF or ICO file of up to 10 MB. Folders in
    the path are made. Names that mean something else to Windows are refused, such
    as `CON.png` and `a:b.png`.

    A JPEG or WebP photo that a camera took on its side is stored upright, without
    what else the camera noted in it, such as the place. Of a JPEG that holds
    several pictures, as some phones write, the first is stored, or refused when it
    is over 10 MB by itself. Any other photo that can't be turned, or would be over
    10 MB then, is stored as it came, with those notes.

    When something has this path, the picture gets a free one beside it, such as
    `icons/led (2).png`: use the `src` of the answer. With `overwrite=true` it
    replaces the picture that is there. Effects that use that one show the new one
    when they start again.
    """
    stored = await ledfx.assets.store(
        body.path, body.file, allow_overwrite=body.overwrite
    )
    return Asset.of("user", stored)


@router.delete("/assets", status=204, errors=[NotFound, NotReady])
async def delete_asset(path: AssetPath, ledfx: LedFxDep) -> None:
    """Delete a picture of the user's.

    LedFx doesn't check whether something uses it, which GET /assets/usage tells:
    effects that show the picture lose it, and so do presets and scenes with such
    an effect. A folder that this leaves empty goes too. The built-in pictures
    can't be deleted.
    """
    await images.delete_asset(ledfx, path)


@router.get("/assets/usage", errors=[NotFound])
async def get_asset_usage(path: AssetPath, ledfx: LedFxDep) -> Usage:
    """Get what uses a picture of the user's: what loses it when it is deleted."""
    return Usage.of(await images.asset_usage(ledfx, path))


@router.get(
    "/images/content",
    responses={200: Binary("image/*")},
    errors=[NotFound, NotReady],
)
async def get_image(
    src: PictureSrc, ledfx: LedFxDep, version: PictureVersion | None = None
) -> web.Response:
    """Get a picture as it is stored.

    Looking at a picture downloads nothing, here and in the other GET /images/…
    routes: one from the web is a 404 until an effect has shown it, or POST
    /image-cache/refresh has fetched it.
    """
    return _response(await images.picture(ledfx, src))


@router.get(
    "/images/thumbnail",
    responses={200: Binary("image/*")},
    errors=[NotFound, NotReady],
)
async def get_image_thumbnail(
    src: PictureSrc,
    ledfx: LedFxDep,
    size_px: SizePx = images.DEFAULT_THUMBNAIL_SIZE,
    dimension: Literal["max", "width", "height"] = "max",
    animated: bool = True,
    version: PictureVersion | None = None,
) -> web.Response:
    """Get a small copy of a picture.

    size_px is its width, its height, or the longer of the two (`max`). It is a
    PNG, or a WebP when the picture is animated; with animated=false a PNG of the
    first frame.
    """
    options = images.ThumbnailOptions(size_px, dimension, animated)
    return _response(await images.thumbnail(ledfx, src, options))


@router.get("/images/frames", errors=[NotFound, NotReady])
async def list_image_frames(
    src: PictureSrc,
    ledfx: LedFxDep,
    size_px: SizePx = images.DEFAULT_THUMBNAIL_SIZE,
    max_frames: Annotated[int, Field(ge=1, le=MAX_IMAGE_FRAMES)] = MAX_IMAGE_FRAMES,
) -> PictureFrames:
    """List the frames of an animated picture, from the first.

    Frames that are larger than size_px are made smaller. 503 when it takes longer
    than 10 seconds: ask for fewer or smaller ones.
    """
    found = await images.frames(ledfx, src, size_px=size_px, max_frames=max_frames)
    return PictureFrames(frame_count=found.total, frames=found.jpegs)


@router.get("/images/gradients", errors=[NotFound, NotReady])
async def get_image_gradients(src: PictureSrc, ledfx: LedFxDep) -> PictureColors:
    """Get gradients made of a picture's colors."""
    return PictureColors.of(await images.gradients(ledfx, src))


@router.get("/image-cache", errors=[NotReady])
async def get_image_cache() -> ImageCacheState:
    """Get what LedFx keeps of pictures from the web, and of thumbnails."""
    stats = await asyncio.to_thread(images.image_cache().get_stats)
    return ImageCacheState(
        size_bytes=stats["total_size"],
        max_size_bytes=stats["max_size"],
        count=stats["total_count"],
        max_count=stats["max_count"],
        pictures=[CachedPicture.of(entry) for entry in stats["entries"]],
    )


@router.delete("/image-cache", status=204, errors=[NotReady])
async def delete_image_cache(url: PictureUrl | None = None) -> None:
    """Empty the cache, or with url drop that picture and its thumbnails.

    204 whether or not it was cached. LedFx downloads a picture again when an
    effect shows it.
    """
    cache = images.image_cache()
    if url is None:
        await asyncio.to_thread(cache.clear)
    else:
        await asyncio.to_thread(cache.delete_all_for_url, url)


@router.post("/image-cache/refresh", errors=[NotReady])
async def refresh_cached_image(body: RefreshPicture) -> CachedPicture:
    """Download a picture from the web, for the first time or because it changed.

    LedFx keeps it, and makes its thumbnails when they are asked for. 503 when the
    download fails; a picture that LedFx had stays then. 503 also when it takes
    longer than 10 seconds: it can still finish after that, and replace the picture.
    """
    return CachedPicture.of(await images.download(body.url))


def _response(picture: images.PictureFile) -> web.Response:
    return web.Response(body=picture.data, content_type=picture.content_type)
