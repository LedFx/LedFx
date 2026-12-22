import asyncio
import logging
import os
from json import JSONDecodeError

import pybase64
from aiohttp import web
from PIL import Image

from ledfx import assets, images
from ledfx.api import RestEndpoint
from ledfx.utils import open_gif

_LOGGER = logging.getLogger(__name__)


class GetGifFramesEndpoint(RestEndpoint):
    ENDPOINT_PATH = "/api/get_gif_frames"

    async def post(self, request: web.Request) -> web.Response:
        """Open GIF resource and return frames

        Args:
            request (web.Request): The request object containing the `path_url` to open.

        Returns:
            web.Response: The HTTP response object containing the frames of the GIF.
        """
        try:
            data = await request.json()
        except JSONDecodeError:
            return await self.json_decode_error()

        path_url = data.get("path_url")

        if not isinstance(path_url, str):
            return await self.invalid_request(
                'Required string attribute "path_url" was not provided'
            )

        # Not on the threads of asset_work: this may download the picture, and
        # the other pictures would wait for a server that doesn't answer.
        picture = await asyncio.to_thread(
            _open_in_memory, path_url, self._ledfx.config_dir
        )
        if not picture:
            return await self.invalid_request(
                f"Failed to open GIF image from: {path_url}"
            )
        frames = await self._ledfx.asset_work.decode(_base64_frames, picture)

        response = {
            "status": "success",
            "frame_count": len(frames),
            "frames": frames,
        }

        return await self.bare_request_success(response)


def _open_in_memory(path_url: str, config_dir: str) -> Image.Image | None:
    """The GIF, read into memory: while its file is open, Windows can't replace
    or delete it, and the frames take a while."""
    picture = open_gif(path_url, config_dir=config_dir)
    if picture is None or not picture.filename:
        return picture
    with picture:
        return Image.open(assets.read_picture(os.fsdecode(picture.filename)))


def _base64_frames(picture: Image.Image) -> list[str]:
    """Every frame as a base64 JPEG. Closes the picture."""
    with picture:
        return [pybase64.b64encode_as_string(f) for f in images.jpeg_frames(picture)]
