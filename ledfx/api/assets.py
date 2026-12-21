"""API endpoints for asset management. They touch the disk and decode
pictures, so the work runs off the event loop."""

import asyncio
import logging

from aiohttp import BodyPartReader, web

from ledfx import assets
from ledfx.api import RestEndpoint

_LOGGER = logging.getLogger(__name__)


class AssetsEndpoint(RestEndpoint):
    """
    REST API endpoint for asset management.

    Provides secure upload, download, deletion, and listing of image assets
    stored under .ledfx/assets directory.
    """

    ENDPOINT_PATH = "/api/assets"

    async def get(self) -> web.Response:
        """
        List all available assets with metadata.

        Returns:
            Bare JSON response with list of asset metadata objects,
            each containing path, size, modified timestamp, width, and height,
            or error response if listing fails.
        """
        try:
            async with self._ledfx.asset_work.metadata:
                asset_list = await self._ledfx.asset_work.decode(
                    assets.list_assets, self._ledfx.config_dir
                )
            return await self.bare_request_success({"assets": asset_list})
        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Failed to list assets: %s", e)
            return await self.internal_error(message=f"Failed to list assets: {e}")

    async def post(self, request: web.Request) -> web.Response:
        """
        Upload a new asset.

        Expects multipart/form-data with:
            - file: The image file to upload
            - path: Relative path where the asset should be stored

        Returns:
            Success response with normalized asset path,
            or error response if validation fails or path is invalid.
        """
        file_data = None
        asset_path = None

        if not request.content_type.startswith("multipart/"):
            return await self.invalid_request(
                message="Upload must be multipart/form-data"
            )
        # A picture may be larger than the server lets other requests be.
        max_size = assets.DEFAULT_MAX_ASSET_SIZE_BYTES
        reader = await request.clone(client_max_size=max_size).multipart()
        while True:
            part = await reader.next()
            if part is None:
                break

            if not isinstance(part, BodyPartReader):
                return await self.invalid_request(
                    message="Nested multipart uploads are not supported",
                    resp_code=400,
                )

            if part.name == "file":
                try:
                    file_data = await part.read(decode=False)
                except web.HTTPRequestEntityTooLarge:
                    return await self.invalid_request(
                        message=f"File too large (max {max_size // 1024**2}MB)"
                    )
            elif part.name == "path":
                asset_path = (await part.read(decode=True)).decode("utf-8")

        if not file_data or not asset_path:
            return await self.invalid_request(
                message="Missing file or path",
                type="error",
            )

        # Save the asset
        success, _, error = await asyncio.to_thread(
            assets.save_asset,
            self._ledfx.config_dir,
            asset_path,
            file_data,
            allow_overwrite=True,
        )

        if not success:
            return await self.invalid_request(
                message=error or "Failed to save asset",
                type="error",
            )

        return await self.request_success(
            type="success",
            message=f"Asset uploaded: {asset_path}",
            data={"path": asset_path},
        )

    async def delete(self, request: web.Request) -> web.Response:
        """
        Delete an asset.

        Supports both query parameter and JSON body for browser compatibility.

        Query Parameters:
            path (optional): Relative path to asset to delete

        Request Body (JSON, fallback):
            path (optional): Relative path to asset to delete

        Returns:
            Success response if asset was deleted,
            or error response if path is invalid or asset doesn't exist.
        """
        # Try query parameter first (preferred for DELETE)
        asset_path = request.query.get("path")

        # Fallback to JSON body if no query parameter
        if not asset_path:
            try:
                data = await request.json()
                asset_path = data.get("path")
            except Exception:  # noqa: BLE001, S110
                pass

        if not asset_path or not isinstance(asset_path, str):
            return await self.invalid_request(
                message="No path provided for deletion",
                type="error",
            )

        try:
            async with self._ledfx.asset_work.metadata:
                success, error = await asyncio.to_thread(
                    assets.delete_asset, self._ledfx.config_dir, asset_path
                )

            if not success:
                return await self.invalid_request(
                    message=error or f"Failed to delete asset: {asset_path}",
                    type="error",
                )

            return await self.request_success(
                type="success",
                message=f"Asset deleted: {asset_path}",
                data={"deleted": True, "path": asset_path},
            )

        except Exception as e:  # noqa: BLE001
            _LOGGER.warning("Failed to delete asset %s: %s", asset_path, e)
            return await self.internal_error(message=f"Failed to delete asset: {e}")
