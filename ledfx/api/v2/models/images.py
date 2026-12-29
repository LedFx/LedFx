"""v2 models of pictures: the user's assets, the built-in ones, and those from the
web, which are cached."""

import posixpath
import re
from datetime import datetime
from typing import Annotated, Self

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field

from ledfx.api.v2.core.form import UploadFile
from ledfx.assets import (
    BUILTIN_NAMES,
    BUILTIN_PREFIX,
    DEFAULT_MAX_ASSET_SIZE_BYTES,
    PICTURE_FILE_TOO_LARGE,
    AssetSource,
    ListedAsset,
    replaced_by,
)
from ledfx.images import (
    CONTENT_TYPES,
    MAX_THUMBNAIL_SIZE,
    MIN_THUMBNAIL_SIZE,
    is_url,
    picture_of,
)
from ledfx.libraries.cache import CachedImage
from ledfx.messages import BadValue, Message
from ledfx.utilities.gradient_extraction import PictureGradients

_CLOSED = ConfigDict(extra="forbid", frozen=True)

_MAX_SRC_LENGTH = 2048


def _with_plain_scheme(src: object) -> object:
    """HTTPS:// and Builtin:// mean the same as in small letters."""
    if not isinstance(src, str):
        return src
    return re.sub(
        r"^(https?|builtin)://", lambda m: m[0].lower(), src, flags=re.IGNORECASE
    )


def _no_folder_above(src: str) -> str:
    """A picture's path names no folder above another (..). The list never
    shows one, and after a link in the folder it would name another picture
    than it reads as."""
    if not is_url(src) and ".." in re.split(r"[\\/]", src.removeprefix(BUILTIN_PREFIX)):
        raise BadValue(
            Message(
                "picture_path_names_folder_above",
                "The path of a picture can't have '..' in it",
            )
        )
    return src


PictureSrc = Annotated[
    str,
    Field(
        min_length=1,
        max_length=_MAX_SRC_LENGTH,
        description="A picture: `icons/led.png` in the user's assets,"
        " `builtin://flame.webp`, or the http(s) URL of one that LedFx has a copy of.",
    ),
    BeforeValidator(_with_plain_scheme),
    AfterValidator(_no_folder_above),
]
PictureVersion = Annotated[
    str,
    Field(
        max_length=128,
        description="Ignored. Give another one when the picture has changed under the"
        " same src, so that a browser asks again.",
    ),
]


def _named_plainly(src: str) -> str:
    if picture_of(src) != src:
        raise BadValue(
            Message(
                "image_not_a_picture",
                "Give the src of a picture, such as icons/led.png, or null for none",
            )
        )
    return src


# The image of a scene or a playlist
OwnPicture = Annotated[PictureSrc, AfterValidator(_named_plainly)] | None
OWN_PICTURE = (
    "Its picture, as the routes of images take it in src; null when it has none"
)
AssetPath = Annotated[
    str,
    Field(
        min_length=1,
        max_length=_MAX_SRC_LENGTH,
        description="Where it is in the user's assets, for example `icons/led.png`.",
    ),
    AfterValidator(_no_folder_above),
]
PictureUrl = Annotated[
    str,
    Field(min_length=1, max_length=_MAX_SRC_LENGTH, pattern=r"^https?://"),
    BeforeValidator(_with_plain_scheme),
]
SizePx = Annotated[int, Field(ge=MIN_THUMBNAIL_SIZE, le=MAX_THUMBNAIL_SIZE)]


class Asset(BaseModel):
    """A picture of the user's or a built-in one. One that LedFx can't read has no
    width, height and format."""

    model_config = _CLOSED

    src: str = Field(description="What the other routes and effect settings take.")
    source: AssetSource
    path: str
    name: str = Field(
        description="For people: `Flame`, or the file name of one of the user's."
    )
    replaces: list[str] = Field(
        description="The src of each picture of an older LedFx that this one shows in"
        " place of. A setting can still have one of them."
    )
    size_bytes: int
    modified_at: datetime
    width: int | None
    height: int | None
    format: str | None = Field(description="Such as `PNG` or `GIF`.")
    frame_count: int
    animated: bool

    @classmethod
    def of(cls, source: AssetSource, asset: ListedAsset) -> Self:
        file_name = posixpath.basename(asset.path)
        return cls(
            src=asset.path if source == "user" else BUILTIN_PREFIX + asset.path,
            source=source,
            path=asset.path,
            name=file_name
            if source == "user"
            else BUILTIN_NAMES.get(asset.path, file_name),
            replaces=[] if source == "user" else replaced_by(asset.path),
            size_bytes=asset.size,
            modified_at=datetime.fromisoformat(asset.modified),
            width=asset.width or None,
            height=asset.height or None,
            format=asset.format,
            frame_count=asset.n_frames,
            animated=asset.is_animated,
        )


class AssetUpload(BaseModel):
    """POST /assets: a form with a picture."""

    model_config = _CLOSED

    path: AssetPath
    file: Annotated[
        bytes,
        UploadFile(
            max_bytes=DEFAULT_MAX_ASSET_SIZE_BYTES, too_large=PICTURE_FILE_TOO_LARGE
        ),
    ] = Field(description="The picture, up to 10 MB.")
    overwrite: bool = Field(
        default=False,
        description="Replace the picture that has this path, instead of storing"
        " this one beside it.",
    )


class AcceptedTypes(BaseModel):
    """What POST /assets takes."""

    model_config = _CLOSED

    extensions: list[str] = Field(
        description="How the name of a file may end, in small or capital letters.",
        examples=[[".gif", ".png"]],
    )
    max_size_bytes: int


class PictureFrames(BaseModel):
    """The first frames of a picture."""

    model_config = _CLOSED

    frame_count: int = Field(description="How many the picture has in all.")
    frames: list[str] = Field(description="Each a JPEG, in base64.")


class PictureColors(BaseModel):
    """Gradients made of a picture's colors, as CSS linear-gradients, which is
    what gradient settings take."""

    model_config = _CLOSED

    led_safe: str = Field(description="The colors as they are in the picture.")
    led_punchy: str = Field(description="Stronger colors.")
    led_max: str = Field(description="The strongest and brightest colors.")
    background_color: str | None = Field(
        description="The color that most of the picture has, as `#rrggbb`."
    )

    @classmethod
    def of(cls, gradients: PictureGradients) -> Self:
        return cls(
            led_safe=gradients["led_safe"]["gradient"],
            led_punchy=gradients["led_punchy"]["gradient"],
            led_max=gradients["led_max"]["gradient"],
            background_color=gradients["metadata"]["background_color"],
        )


class CachedPicture(BaseModel):
    """A picture from the web, as LedFx keeps it."""

    model_config = _CLOSED

    url: str
    cached_at: datetime
    last_used_at: datetime
    use_count: int
    size_bytes: int
    content_type: str
    width: int | None
    height: int | None
    format: str | None
    frame_count: int
    animated: bool

    @classmethod
    def of(cls, entry: CachedImage) -> Self:
        return cls(
            url=entry["url"],
            cached_at=datetime.fromisoformat(entry["cached_at"]),
            last_used_at=datetime.fromisoformat(entry["last_accessed"]),
            use_count=entry["access_count"],
            size_bytes=entry["file_size"],
            # What the server said may be wrong
            content_type=CONTENT_TYPES.get(
                entry["format"] or "", entry["content_type"]
            ),
            width=entry["width"] or None,
            height=entry["height"] or None,
            format=entry["format"],
            frame_count=entry["n_frames"],
            animated=entry["is_animated"],
        )


class ImageCacheState(BaseModel):
    """What LedFx keeps of pictures: those from the web, and thumbnails. Over a
    limit, those that were not used for longest go."""

    model_config = _CLOSED

    size_bytes: int = Field(description="Of the pictures and all thumbnails.")
    max_size_bytes: int
    count: int = Field(description="Of the pictures and all thumbnails.")
    max_count: int
    pictures: list[CachedPicture] = Field(
        description="Those from the web, the most used first."
    )


class RefreshPicture(BaseModel):
    """POST /image-cache/refresh: the picture to download."""

    model_config = _CLOSED

    url: PictureUrl
