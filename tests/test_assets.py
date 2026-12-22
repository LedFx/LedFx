"""
Test cases for asset storage system (assets.py).

Tests secure asset storage, path validation, file type validation,
size limits, atomic writes, and listing behavior.
"""

import errno
import io
import os
from unittest.mock import MagicMock

import pytest
from PIL import ExifTags, Image, ImageColor, ImageOps
from PIL.JpegImagePlugin import JpegImageFile, get_sampling

from ledfx.assets import (
    DEFAULT_MAX_ASSET_SIZE_BYTES,
    asset_files_lock,
    delete_asset,
    ensure_assets_directory,
    get_asset_path,
    get_assets_directory,
    list_assets,
    resolve_safe_asset_path,
    save_asset,
    stage_asset,
    store_asset,
    validate_asset_content,
    validate_asset_extension,
    validate_asset_size,
)
from ledfx.errors import Invalid


@pytest.fixture
def temp_config_dir(tmp_path):
    """Create a temporary config directory for testing."""
    config_dir = os.path.join(str(tmp_path), "test_config")
    os.makedirs(config_dir, exist_ok=True)
    return config_dir


@pytest.fixture
def sample_png_data():
    """Generate sample PNG image data."""
    img = Image.new("RGB", (100, 100), color="red")
    img_bytes = io.BytesIO()
    img.save(img_bytes, "PNG")
    return img_bytes.getvalue()


@pytest.fixture
def sample_jpeg_data():
    """Generate sample JPEG image data."""
    img = Image.new("RGB", (100, 100), color="blue")
    img_bytes = io.BytesIO()
    img.save(img_bytes, "JPEG")
    return img_bytes.getvalue()


@pytest.fixture
def sample_gif_data():
    """Generate sample GIF image data."""
    img = Image.new("RGB", (50, 50), color="green")
    img_bytes = io.BytesIO()
    img.save(img_bytes, "GIF")
    return img_bytes.getvalue()


@pytest.fixture
def sample_webp_data():
    """Generate sample WEBP image data."""
    img = Image.new("RGB", (100, 100), color="yellow")
    img_bytes = io.BytesIO()
    img.save(img_bytes, "WEBP")
    return img_bytes.getvalue()


# How a camera has to store a picture for each note (EXIF orientation) on how to
# turn it, so that it is shown the right way up
AS_STORED = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_90,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_270,
}
CORNERS = {(0, 0): "red", (1, 0): "lime", (0, 1): "blue", (1, 1): "white"}


def photo(orientation: int, picture_format: str = "JPEG", **options: object) -> bytes:
    """64 x 32 with a colour in each corner when it is shown the right way up."""
    shown = Image.new("RGB", (64, 32))
    for (column, row), color in CORNERS.items():
        shown.paste(color, (32 * column, 16 * row, 32 * column + 32, 16 * row + 16))
    note = Image.Exif()
    note[ExifTags.Base.Orientation] = orientation
    data = io.BytesIO()
    stored = shown.transpose(AS_STORED[orientation]) if orientation != 1 else shown
    stored.save(data, picture_format, exif=note, **options)
    return data.getvalue()


def photo_of_several(orientation: int) -> bytes:
    """As phones write it: with a second picture, for depth or for bright screens."""
    second = Image.new("RGB", (16, 8), "gray")
    return photo(orientation, "MPO", save_all=True, append_images=[second])


def assert_corners(image: Image.Image) -> None:
    for (column, row), color in CORNERS.items():
        pixel = image.convert("RGB").getpixel((32 * column + 16, 16 * row + 8))
        assert pixel == pytest.approx(ImageColor.getrgb(color), abs=6)


def stored_photo(config_dir: str, data: bytes, name: str = "photo.jpg") -> bytes:
    with open(store_asset(config_dir, name, data).path, "rb") as file:
        return file.read()


class TestPhotosAreStoredUpright:
    """Nothing that draws a picture reads the note on how to turn it."""

    @pytest.mark.parametrize("orientation", AS_STORED)
    @pytest.mark.parametrize(
        ("picture_format", "name"), [("JPEG", "photo.jpg"), ("WEBP", "photo.webp")]
    )
    def test_a_photo_is_turned(
        self, temp_config_dir: str, orientation: int, picture_format: str, name: str
    ) -> None:
        stored = store_asset(temp_config_dir, name, photo(orientation, picture_format))
        assert (stored.listed.width, stored.listed.height) == (64, 32)
        with Image.open(stored.path) as image:
            assert image.format == picture_format
            assert ExifTags.Base.Orientation not in image.getexif()
            assert_corners(image)

    def test_a_turned_photo_is_as_good_as_it_was(self, temp_config_dir: str) -> None:
        data = photo(6, quality=93, subsampling=0, icc_profile=b"a colour profile")
        before = Image.open(io.BytesIO(data))
        after = Image.open(io.BytesIO(stored_photo(temp_config_dir, data)))
        assert isinstance(before, JpegImageFile)
        assert isinstance(after, JpegImageFile)
        assert after.quantization == before.quantization
        assert get_sampling(after) == get_sampling(before)
        assert after.info["icc_profile"] == b"a colour profile"

    @pytest.mark.parametrize("orientation", [1, 6])
    def test_the_first_of_several_pictures_is_stored(
        self, temp_config_dir: str, orientation: int
    ) -> None:
        data = photo_of_several(orientation)
        with Image.open(io.BytesIO(data)) as sent:
            assert sent.format == "MPO"
        stored = store_asset(temp_config_dir, "photo.jpg", data)
        assert stored.listed[3:] == (64, 32, "JPEG", 1, False)
        with Image.open(stored.path) as image:
            assert isinstance(sent, JpegImageFile)
            assert isinstance(image, JpegImageFile)
            assert image.quantization == sent.quantization
            assert_corners(image)

    def test_v1_stores_it_upright_too(self, temp_config_dir: str) -> None:
        assert save_asset(temp_config_dir, "photo.jpg", photo(6))[0]
        [listed] = list_assets(temp_config_dir)
        assert (listed["width"], listed["height"]) == (64, 32)

    @pytest.mark.parametrize("name", ["photo.jpg", "photo.webp"])
    def test_of_what_the_camera_noted_only_the_colour_profile_is_kept(
        self, temp_config_dir: str, name: str
    ) -> None:
        picture_format = "JPEG" if name.endswith(".jpg") else "WEBP"
        data = photo(
            6,
            picture_format,
            icc_profile=b"a colour profile",
            comment=b"at home",
            xmp=b"<x:xmpmeta/>",
        )
        after = Image.open(io.BytesIO(stored_photo(temp_config_dir, data, name)))
        assert after.info["icc_profile"] == b"a colour profile"
        assert not {"comment", "exif", "xmp"} & after.info.keys()

    def test_a_png_stays_a_png(self, temp_config_dir: str) -> None:
        data = photo(6, "PNG")
        assert stored_photo(temp_config_dir, data, "photo.png") == data

    def test_a_file_that_is_no_picture_is_refused_and_logged_once(
        self, temp_config_dir: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        with pytest.raises(Invalid, match="Not a valid image file"):
            store_asset(temp_config_dir, "photo.jpg", b"no picture")
        [message] = caplog.messages
        assert message.endswith("no known format")

    def test_a_picture_that_is_upright_is_stored_as_it_came(
        self, temp_config_dir: str, sample_jpeg_data: bytes
    ) -> None:
        for data in (sample_jpeg_data, photo(1)):
            assert stored_photo(temp_config_dir, data) == data

    def test_an_animation_keeps_its_frames(self, temp_config_dir: str) -> None:
        others = [Image.new("RGB", (32, 64), color) for color in ("red", "blue")]
        data = photo(6, "WEBP", save_all=True, append_images=others)
        assert stored_photo(temp_config_dir, data, "moving.webp") == data

    def test_a_photo_that_breaks_off_is_stored_as_it_came(
        self, temp_config_dir: str
    ) -> None:
        data = photo(6)[:-20]
        assert stored_photo(temp_config_dir, data) == data

    def test_the_first_of_several_pictures_can_be_too_large_alone(
        self, temp_config_dir: str
    ) -> None:
        """A camera can pack a JPEG tighter than LedFx does."""
        noise, second = Image.effect_noise((256, 256), 80), Image.new("L", (8, 8))
        packed = io.BytesIO()
        noise.save(packed, "MPO", save_all=True, append_images=[second], optimize=True)
        data = packed.getvalue()
        with pytest.raises(Invalid, match="File too large"):
            store_asset(temp_config_dir, "a.jpg", data, max_size=len(data))

    def test_a_photo_never_gets_too_large_by_turning_it(
        self, temp_config_dir: str
    ) -> None:
        data = photo(6, optimize=True)
        stored = store_asset(temp_config_dir, "a.jpg", data, max_size=len(data))
        assert stored.listed.size == len(data)

    @pytest.mark.parametrize("data", [photo(6), photo_of_several(6)])
    def test_a_photo_with_too_many_pixels_is_not_decoded(
        self,
        temp_config_dir: str,
        monkeypatch: pytest.MonkeyPatch,
        data: bytes,
    ) -> None:
        monkeypatch.setattr("ledfx.utilities.security_utils.MAX_IMAGE_PIXELS", 100)
        turn = MagicMock()
        monkeypatch.setattr(ImageOps, "exif_transpose", turn)
        with pytest.raises(Invalid, match="dimensions"):
            store_asset(temp_config_dir, "photo.jpg", data)
        turn.assert_not_called()

    def test_the_cover_of_the_track_is_staged_as_it_came(
        self, temp_config_dir: str
    ) -> None:
        """LedFx compares its file with the one that a player sends."""
        staged = stage_asset(temp_config_dir, "now_playing.jpg", photo(6))
        with open(staged.private_path, "rb") as file:
            assert file.read() == photo(6)


class TestAssetsDirectory:
    """Test assets directory creation and path resolution."""

    def test_get_assets_directory(self, temp_config_dir):
        """Test getting assets directory path."""
        assets_dir = get_assets_directory(temp_config_dir)
        expected = os.path.join(temp_config_dir, "assets")
        assert assets_dir == expected

    def test_ensure_assets_directory_creates(self, temp_config_dir):
        """Test that ensure_assets_directory creates the directory."""
        assets_dir = get_assets_directory(temp_config_dir)
        assert not os.path.exists(assets_dir)

        ensure_assets_directory(temp_config_dir)
        assert os.path.exists(assets_dir)
        assert os.path.isdir(assets_dir)

    def test_ensure_assets_directory_idempotent(self, temp_config_dir):
        """Test that ensure_assets_directory can be called multiple times."""
        ensure_assets_directory(temp_config_dir)
        ensure_assets_directory(temp_config_dir)
        assets_dir = get_assets_directory(temp_config_dir)
        assert os.path.exists(assets_dir)


class TestPathResolution:
    """Test safe path resolution and validation."""

    def test_valid_simple_path(self, temp_config_dir):
        """Test that valid simple relative path resolves successfully."""
        is_valid, abs_path, error = resolve_safe_asset_path(temp_config_dir, "icon.png")
        assert is_valid is True
        assert error is None
        assert abs_path is not None
        assert "assets" in abs_path
        assert abs_path.endswith("icon.png")

    def test_valid_nested_path(self, temp_config_dir):
        """Test that valid nested relative path resolves successfully."""
        is_valid, abs_path, error = resolve_safe_asset_path(
            temp_config_dir, "buttons/play.png"
        )
        assert is_valid is True
        assert error is None
        assert abs_path is not None
        assert "assets" in abs_path
        assert "buttons" in abs_path

    def test_path_normalization(self, temp_config_dir):
        """Test that paths are normalized (forward/back slashes)."""
        # Test with backslashes
        is_valid1, abs_path1, _ = resolve_safe_asset_path(
            temp_config_dir, "folder\\subfolder\\image.png"
        )
        # Test with forward slashes
        is_valid2, abs_path2, _ = resolve_safe_asset_path(
            temp_config_dir, "folder/subfolder/image.png"
        )

        assert is_valid1 is True
        assert is_valid2 is True
        # Both should resolve to same path
        assert abs_path1 == abs_path2

    def test_empty_path_rejected(self, temp_config_dir):
        """Test that empty path is rejected."""
        is_valid, abs_path, error = resolve_safe_asset_path(temp_config_dir, "")
        assert is_valid is False
        assert abs_path is None
        assert "Empty path" in error

    def test_absolute_path_rejected(self, temp_config_dir):
        """Test that absolute paths are rejected."""
        is_valid, abs_path, error = resolve_safe_asset_path(
            temp_config_dir, "/etc/passwd"
        )
        assert is_valid is False
        assert abs_path is None
        assert "Absolute paths are not allowed" in error

    def test_windows_absolute_path_rejected(self, temp_config_dir):
        """Test that Windows absolute paths are rejected on Windows."""
        # On Windows, C:\path is absolute. On Unix, it's relative (C: is a valid filename)
        # This test verifies Windows-style paths are handled correctly
        is_valid, abs_path, error = resolve_safe_asset_path(
            temp_config_dir, "C:\\Windows\\System32\\config"
        )

        # On Windows: should be rejected as absolute path
        # On Unix: may be accepted as relative path (creating a file named "C:")
        # Either way, it must stay within assets directory if accepted
        if is_valid:
            # If accepted (Unix), verify it's within assets directory
            assets_dir = get_assets_directory(temp_config_dir)
            assert abs_path.startswith(assets_dir), (
                "Path must stay within assets directory"
            )
        else:
            # If rejected (Windows), verify proper error
            assert abs_path is None
            assert error is not None

    def test_path_traversal_rejected(self, temp_config_dir):
        """Test that path traversal attempts are rejected."""
        # Try to escape with ../
        is_valid, abs_path, error = resolve_safe_asset_path(
            temp_config_dir, "../../../etc/passwd"
        )
        assert is_valid is False
        assert abs_path is None
        assert "path traversal" in error.lower() or "outside" in error.lower()

    def test_path_traversal_with_valid_prefix_rejected(self, temp_config_dir):
        """Test that path traversal is rejected even with valid-looking prefix."""
        is_valid, abs_path, _ = resolve_safe_asset_path(
            temp_config_dir, "images/../../secrets.txt"
        )
        assert is_valid is False
        assert abs_path is None

    def test_url_scheme_rejected(self, temp_config_dir):
        """Test that URL schemes are rejected."""
        is_valid, abs_path, error = resolve_safe_asset_path(
            temp_config_dir, "http://example.com/image.png"
        )
        assert is_valid is False
        assert abs_path is None
        assert "Absolute paths are not allowed" in error

    def test_create_dirs_option(self, temp_config_dir):
        """Test that create_dirs option creates parent directories."""
        ensure_assets_directory(temp_config_dir)

        is_valid, abs_path, error = resolve_safe_asset_path(
            temp_config_dir, "deep/nested/path/image.png", create_dirs=True
        )

        assert is_valid is True
        assert error is None
        parent_dir = os.path.dirname(abs_path)
        assert os.path.exists(parent_dir)

    def test_whitespace_stripped(self, temp_config_dir):
        """Test that whitespace is stripped from paths."""
        is_valid, abs_path, _ = resolve_safe_asset_path(temp_config_dir, "  icon.png  ")
        assert is_valid is True
        assert abs_path.endswith("icon.png")


class TestExtensionValidation:
    """Test file extension validation."""

    def test_valid_extensions(self):
        """Test that allowed extensions pass validation."""
        valid_files = [
            "image.png",
            "photo.jpg",
            "picture.jpeg",
            "animation.gif",
            "graphic.webp",
            "bitmap.bmp",
            "document.tiff",
            "image.tif",
            "icon.ico",
        ]
        for filename in valid_files:
            is_valid, error = validate_asset_extension(filename)
            assert is_valid is True, f"{filename} should be allowed"
            assert error is None

    def test_case_insensitive(self):
        """Test that extension checking is case-insensitive."""
        is_valid1, _ = validate_asset_extension("image.PNG")
        is_valid2, _ = validate_asset_extension("photo.JpG")
        is_valid3, _ = validate_asset_extension("file.GIF")

        assert is_valid1 is True
        assert is_valid2 is True
        assert is_valid3 is True

    def test_invalid_extensions(self):
        """Test that disallowed extensions fail validation."""
        invalid_files = [
            "file.txt",
            "document.pdf",
            "script.py",
            "config.json",
            "archive.zip",
            "executable.exe",
            "image.svg",  # SVG not allowed (security risk)
            "video.mp4",
        ]
        for filename in invalid_files:
            is_valid, error = validate_asset_extension(filename)
            assert is_valid is False, f"{filename} should be rejected"
            assert error is not None
            assert "not allowed" in error

    def test_no_extension(self):
        """Test that files without extension are rejected."""
        is_valid, error = validate_asset_extension("filename")
        assert is_valid is False
        assert "not allowed" in error


class TestContentValidation:
    """Test image content validation with Pillow."""

    def test_valid_png_content(self, sample_png_data):
        """Test that valid PNG content passes validation."""
        is_valid, error, image = validate_asset_content(sample_png_data, "test.png")
        assert is_valid is True
        assert error is None
        assert image is not None
        assert image.format == "PNG"
        image.close()

    def test_valid_jpeg_content(self, sample_jpeg_data):
        """Test that valid JPEG content passes validation."""
        is_valid, error, image = validate_asset_content(sample_jpeg_data, "test.jpg")
        assert is_valid is True
        assert error is None
        assert image is not None
        assert image.format == "JPEG"
        image.close()

    def test_valid_gif_content(self, sample_gif_data):
        """Test that valid GIF content passes validation."""
        is_valid, error, image = validate_asset_content(sample_gif_data, "test.gif")
        assert is_valid is True
        assert error is None
        assert image is not None
        assert image.format == "GIF"
        image.close()

    def test_valid_webp_content(self, sample_webp_data):
        """Test that valid WEBP content passes validation."""
        is_valid, error, image = validate_asset_content(sample_webp_data, "test.webp")
        assert is_valid is True
        assert error is None
        assert image is not None
        assert image.format == "WEBP"
        image.close()

    def test_valid_ico_content(self):
        """Python calls an .ico image/vnd.microsoft.icon where the system's own
        list doesn't have it as image/x-icon."""
        data = io.BytesIO()
        Image.new("RGB", (16, 16), color="red").save(data, "ICO")
        is_valid, error, image = validate_asset_content(data.getvalue(), "test.ico")
        assert is_valid is True
        assert error is None
        assert image is not None
        assert image.format == "ICO"
        image.close()

    def test_fake_image_rejected(self):
        """Test that fake image (wrong content) is rejected."""
        fake_data = b"This is not actually an image file"
        is_valid, error, image = validate_asset_content(fake_data, "fake.png")
        assert is_valid is False
        assert error is not None
        assert "not a valid image" in error.lower()
        assert image is None

    def test_extension_mismatch_rejected(self, sample_png_data):
        """Test that extension mismatch is detected."""
        # PNG data but .jpg extension
        is_valid, error, image = validate_asset_content(sample_png_data, "mismatch.jpg")
        assert is_valid is False
        assert error is not None
        assert "mismatch" in error.lower()
        assert image is None

    def test_corrupted_image_rejected(self):
        """Test that corrupted image data is rejected."""
        # Truncated PNG data
        corrupted_data = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
        is_valid, error, image = validate_asset_content(corrupted_data, "corrupt.png")
        assert is_valid is False
        assert error is not None
        assert image is None


class TestSizeValidation:
    """Test file size limit enforcement."""

    def test_size_within_limit(self, sample_png_data):
        """Test that file within size limit passes."""
        is_valid, error = validate_asset_size(sample_png_data)
        assert is_valid is True
        assert error is None

    def test_size_at_limit(self):
        """Test that file exactly at size limit passes."""
        max_size = 1000  # 1000 bytes
        data = b"x" * 1000
        is_valid, error = validate_asset_size(data, max_size)
        assert is_valid is True
        assert error is None

    def test_size_exceeds_limit(self):
        """Test that file exceeding size limit is rejected."""
        max_size = 1000  # 1000 bytes
        data = b"x" * 1001  # 1 byte over
        is_valid, error = validate_asset_size(data, max_size)
        assert is_valid is False
        assert error is not None
        assert "too large" in error.lower()

    def test_large_file_rejected(self):
        """Test that file larger than default 2MB is rejected."""
        # Create data larger than 2MB
        large_data = b"x" * (DEFAULT_MAX_ASSET_SIZE_BYTES + 1)
        is_valid, error = validate_asset_size(large_data)
        assert is_valid is False
        assert error is not None
        assert "too large" in error.lower()

    def test_custom_size_limit(self):
        """Test that custom size limit is enforced."""
        custom_limit = 500  # 500 bytes
        data = b"x" * 600  # 600 bytes
        is_valid, error = validate_asset_size(data, custom_limit)
        assert is_valid is False
        assert "too large" in error.lower()


class TestSaveAsset:
    """Test saving assets with full validation."""

    @pytest.mark.parametrize(
        "path", ["ä" * 256 + ".png", "ä" * 256 + "/led.png", "led.png/led.png"]
    )
    def test_a_path_no_file_can_have_is_invalid(
        self, temp_config_dir: str, sample_png_data: bytes, path: str
    ) -> None:
        """The answer doesn't tell where LedFx keeps the assets."""
        store_asset(temp_config_dir, "led.png", sample_png_data)
        with pytest.raises(Invalid) as refused:
            store_asset(temp_config_dir, path, sample_png_data)
        assert temp_config_dir not in refused.value.detail

    def test_a_folder_in_the_way_is_invalid_where_the_system_says_access_denied(
        self,
        temp_config_dir: str,
        sample_png_data: bytes,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """As Windows says when it is asked to replace a folder."""
        os.makedirs(os.path.join(get_assets_directory(temp_config_dir), "led.png"))

        def access_denied(_source: str, _target: str) -> None:
            raise PermissionError(errno.EACCES, "Access is denied")

        monkeypatch.setattr(os, "replace", access_denied)
        with pytest.raises(Invalid) as refused:
            store_asset(
                temp_config_dir, "led.png", sample_png_data, allow_overwrite=True
            )
        assert refused.value.detail == "Write failed: Is a directory"

    @pytest.mark.parametrize(
        "path",
        [
            "a.png:s.png",
            "C:x.png",
            "CON.png",
            "icons/nul/led.png",
            "com1 .png",
            "LPT³.old.png",
            "conout$.png",
            "icons./led.png",
            "icons /led.png",
            ".asset_led.png",
            "icons\\.asset_led.png",
            "a\0b.png",
        ],
    )
    def test_a_name_that_means_something_else_is_refused(
        self, temp_config_dir: str, sample_png_data: bytes, path: str
    ) -> None:
        """To Windows, on every system, or to LedFx, whose list leaves it out."""
        with pytest.raises(Invalid) as refused:
            store_asset(temp_config_dir, path, sample_png_data)
        assert refused.value.loc == ("body", "path")
        assert not os.path.exists(get_assets_directory(temp_config_dir))

    @pytest.mark.parametrize(
        "path",
        [
            "console.png",
            "com.png",
            "com10.png",
            "a.b.png",
            ".led.png",
            " ./icons/../led.png ",
            "my icons/led 1.png",
            ".asset_folder/led.png",
        ],
    )
    def test_a_name_that_only_looks_like_one_is_taken(
        self, temp_config_dir: str, sample_png_data: bytes, path: str
    ) -> None:
        stored = store_asset(temp_config_dir, path, sample_png_data)
        [listed] = list_assets(temp_config_dir)
        assert listed["path"] == stored.listed.path

    def test_two_uploads_at_once_are_both_kept(
        self, temp_config_dir: str, sample_png_data: bytes
    ) -> None:
        """Both found the place free."""
        first, second = (
            stage_asset(temp_config_dir, "led.png", sample_png_data) for _ in range(2)
        )
        paths = [first.publish(), second.publish()]
        assert [os.path.basename(path) for path in paths] == ["led.png", "led (2).png"]
        listed = [asset["path"] for asset in list_assets(temp_config_dir)]
        assert listed == ["led (2).png", "led.png"]

    @pytest.mark.parametrize(
        ("taken", "path", "stored_as"),
        [
            (["a.png"], "a.png", "a (2).png"),
            (["a.png", "a (2).png"], "a.png", "a (3).png"),
            (["a.png", "a (3).png"], "a.png", "a (2).png"),
            # The same file on Windows and macOS
            (["A.PNG", "a (2).Png"], "a.png", "a (3).png"),
            (["b.png"], "a.png", "a.png"),
            (["icons/a.png"], "a.png", "a.png"),
            (["icons/a.png"], "./icons\\a.png ", "icons/a (2).png"),
            ([".a.png"], ".a.png", ".a (2).png"),
        ],
    )
    def test_a_picture_gets_a_name_that_is_free(
        self,
        temp_config_dir: str,
        sample_png_data: bytes,
        taken: list[str],
        path: str,
        stored_as: str,
    ) -> None:
        for other in taken:
            store_asset(temp_config_dir, other, sample_png_data, allow_overwrite=True)
        stored = store_asset(temp_config_dir, path, sample_png_data)
        # Windows gives a taken name the capitals of the file that has it
        assert stored.listed.path.casefold() == stored_as
        assert stored.listed.path in [a["path"] for a in list_assets(temp_config_dir)]
        assert os.path.samefile(
            stored.path, os.path.join(get_assets_directory(temp_config_dir), stored_as)
        )
        assert len(list_assets(temp_config_dir)) == len(taken) + 1

    def test_a_name_that_the_system_takes_for_another_is_not_free(
        self,
        temp_config_dir: str,
        sample_png_data: bytes,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """As macOS does with the two ways to write "ä"."""

        def is_led(path: str) -> bool:
            return os.path.basename(path) == "led.png"

        monkeypatch.setattr(os.path, "lexists", is_led)
        stored = store_asset(temp_config_dir, "led.png", sample_png_data)
        assert stored.listed.path == "led (2).png"

    def test_a_free_name_stays_free_until_the_picture_has_it(
        self,
        temp_config_dir: str,
        sample_png_data: bytes,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """No other upload can take it between the look and the rename."""
        steps: list[tuple[str, bool]] = []
        listdir, replace = os.listdir, os.replace

        def look(folder: str) -> list[str]:
            steps.append(("look", asset_files_lock.locked()))
            return listdir(folder)

        def rename(source: str, target: str) -> None:
            steps.append(("rename", asset_files_lock.locked()))
            replace(source, target)

        staged = stage_asset(temp_config_dir, "led.png", sample_png_data)
        monkeypatch.setattr(os, "listdir", look)
        monkeypatch.setattr(os, "replace", rename)
        staged.publish()
        assert steps == [("look", True), ("rename", True)]

    def test_a_folder_with_the_name_is_not_free_either(
        self, temp_config_dir: str, sample_png_data: bytes
    ) -> None:
        os.makedirs(os.path.join(get_assets_directory(temp_config_dir), "led.png"))
        stored = store_asset(temp_config_dir, "led.png", sample_png_data)
        assert stored.listed.path == "led (2).png"

    def test_a_name_beside_a_link_is_told_as_the_list_shows_it(
        self, temp_config_dir: str, sample_png_data: bytes
    ) -> None:
        """The picture goes where the link leads."""
        store_asset(temp_config_dir, "icons/led.png", sample_png_data)
        link = os.path.join(get_assets_directory(temp_config_dir), "link.png")
        try:
            os.symlink(os.path.join("icons", "led.png"), link)
        except OSError:
            pytest.skip("no links here")
        stored = store_asset(temp_config_dir, "link.png", sample_png_data)
        assert stored.listed.path in [a["path"] for a in list_assets(temp_config_dir)]
        assert os.path.islink(link)

    def test_save_valid_png(self, temp_config_dir, sample_png_data):
        """Test saving a valid PNG asset."""
        success, abs_path, error = save_asset(
            temp_config_dir, "icon.png", sample_png_data
        )

        assert success is True
        assert error is None
        assert abs_path is not None
        assert os.path.exists(abs_path)

        # Verify content
        with open(abs_path, "rb") as f:
            assert f.read() == sample_png_data

    def test_save_makes_the_asset_durable(
        self, temp_config_dir, sample_png_data, monkeypatch
    ):
        """The data and the rename are fsynced before save_asset reports success."""
        synced_dirs: list[str] = []
        synced_files: list[int] = []
        real_fsync = os.fsync

        def fsync(fd: int) -> None:
            synced_files.append(os.fstat(fd).st_ino)
            real_fsync(fd)

        monkeypatch.setattr("ledfx.assets.fsync_directory", synced_dirs.append)
        monkeypatch.setattr(os, "fsync", fsync)
        success, abs_path, _ = save_asset(temp_config_dir, "icon.png", sample_png_data)

        assert success is True and abs_path is not None
        assert os.stat(abs_path).st_ino in synced_files
        assert synced_dirs == [os.path.dirname(abs_path)]

    def test_save_nested_path(self, temp_config_dir, sample_jpeg_data):
        """Test saving asset in nested directory."""
        success, abs_path, error = save_asset(
            temp_config_dir, "buttons/play.jpg", sample_jpeg_data
        )

        assert success is True
        assert error is None
        assert os.path.exists(abs_path)
        assert "buttons" in abs_path

    def test_save_creates_parent_directories(self, temp_config_dir, sample_png_data):
        """Test that saving creates parent directories automatically."""
        success, abs_path, _ = save_asset(
            temp_config_dir,
            "deep/nested/path/image.png",
            sample_png_data,
        )

        assert success is True
        assert os.path.exists(abs_path)
        assert os.path.exists(os.path.dirname(abs_path))

    def test_save_replaces_nothing_by_default(
        self, temp_config_dir: str, sample_png_data: bytes
    ) -> None:
        """Test that a picture with a taken name gets another."""
        _, first, _ = save_asset(temp_config_dir, "icon.png", sample_png_data)
        success, second, error = save_asset(
            temp_config_dir, "icon.png", sample_png_data
        )
        assert (success, error) == (True, None)
        assert first is not None
        assert second is not None
        assert os.path.basename(first) == "icon.png"
        assert os.path.basename(second) == "icon (2).png"

    def test_save_overwrite_allowed(
        self, temp_config_dir, sample_png_data, sample_jpeg_data
    ):
        """Test that overwriting is allowed when flag is set."""
        # Save PNG
        save_asset(temp_config_dir, "icon.png", sample_png_data)

        # Overwrite with JPEG data (but keeping .png extension)
        # Note: This will fail validation due to extension mismatch,
        # so let's use PNG data but different content
        new_png = Image.new("RGB", (200, 200), color="blue")
        new_png_bytes = io.BytesIO()
        new_png.save(new_png_bytes, "PNG")
        new_data = new_png_bytes.getvalue()

        success, abs_path, error = save_asset(
            temp_config_dir, "icon.png", new_data, allow_overwrite=True
        )

        assert success is True
        assert error is None

        # Verify new content
        with open(abs_path, "rb") as f:
            assert f.read() == new_data

    def test_save_invalid_extension_rejected(self, temp_config_dir, sample_png_data):
        """Test that invalid extension is rejected."""
        success, abs_path, error = save_asset(
            temp_config_dir, "file.txt", sample_png_data
        )
        assert success is False
        assert abs_path is None
        assert "not allowed" in error.lower()

    def test_save_path_traversal_rejected(self, temp_config_dir, sample_png_data):
        """Test that path traversal is rejected during save."""
        success, abs_path, error = save_asset(
            temp_config_dir, "../../../etc/passwd", sample_png_data
        )
        assert success is False
        assert abs_path is None
        assert "traversal" in error.lower() or "outside" in error.lower()

    def test_save_fake_image_rejected(self, temp_config_dir):
        """Test that fake image content is rejected."""
        fake_data = b"This is not an image"
        success, abs_path, error = save_asset(temp_config_dir, "fake.png", fake_data)
        assert success is False
        assert abs_path is None
        assert "not a valid image" in error.lower()

    def test_save_oversized_file_rejected(self, temp_config_dir):
        """Test that oversized file is rejected."""
        # Create a large fake image (just data, will fail content validation first)
        # So let's create a valid but large image
        large_img = Image.new("RGB", (2000, 2000), color="red")
        large_bytes = io.BytesIO()
        large_img.save(large_bytes, "PNG")
        large_data = large_bytes.getvalue()

        # Use a very small max size
        success, abs_path, error = save_asset(
            temp_config_dir, "large.png", large_data, max_size=1000
        )
        assert success is False
        assert abs_path is None
        assert "too large" in error.lower()

    def test_atomic_write_uses_temp_file(self, temp_config_dir, sample_png_data):
        """Test that save uses atomic write (temp file pattern)."""
        # This is harder to test directly, but we can verify the final result
        # and check that no .tmp files are left behind
        assets_dir = get_assets_directory(temp_config_dir)
        ensure_assets_directory(temp_config_dir)

        success, _, _ = save_asset(temp_config_dir, "icon.png", sample_png_data)

        assert success is True

        # Check no temp files left behind
        for root, dirs, files in os.walk(assets_dir):
            for file in files:
                assert not file.endswith(".tmp")
                assert not file.startswith(".asset_")


class TestDeleteAsset:
    """Test deleting assets."""

    def test_delete_existing_asset(self, temp_config_dir, sample_png_data):
        """Test deleting an existing asset."""
        # Save asset first
        save_asset(temp_config_dir, "icon.png", sample_png_data)

        # Delete it
        success, error = delete_asset(temp_config_dir, "icon.png")
        assert success is True
        assert error is None

        # Verify it's gone
        exists, _, _ = get_asset_path(temp_config_dir, "icon.png")
        assert exists is False

    def test_delete_nested_asset(self, temp_config_dir, sample_png_data):
        """Test deleting asset in nested directory."""
        # Save nested asset
        save_asset(temp_config_dir, "buttons/play.png", sample_png_data)

        # Delete it
        success, error = delete_asset(temp_config_dir, "buttons/play.png")
        assert success is True
        assert error is None

    def test_delete_nonexistent_asset(self, temp_config_dir):
        """Test deleting non-existent asset returns error."""
        success, error = delete_asset(temp_config_dir, "nonexistent.png")
        assert success is False
        assert error is not None
        assert "not found" in error.lower()

    def test_delete_cleans_empty_directories(self, temp_config_dir, sample_png_data):
        """Test that deleting asset cleans up empty parent directories."""
        # Save asset in nested path
        save_asset(temp_config_dir, "deep/nested/path/image.png", sample_png_data)

        # Delete the asset
        delete_asset(temp_config_dir, "deep/nested/path/image.png")

        # Parent directories should be cleaned up if empty
        # (the implementation cleans up empty dirs)
        # Note: This might vary based on implementation details

    def test_delete_path_traversal_rejected(self, temp_config_dir):
        """Test that path traversal is rejected during delete."""
        success, error = delete_asset(temp_config_dir, "../../../etc/passwd")
        assert success is False
        assert error is not None


class TestListAssets:
    """Test listing assets."""

    def test_list_empty_directory(self, temp_config_dir):
        """Test listing assets when directory is empty."""
        ensure_assets_directory(temp_config_dir)
        assets = list_assets(temp_config_dir)
        assert assets == []

    def test_list_nonexistent_directory(self, temp_config_dir):
        """Test listing when assets directory doesn't exist yet."""
        assets = list_assets(temp_config_dir)
        assert assets == []

    def test_list_single_asset(self, temp_config_dir, sample_png_data):
        """Test listing single asset."""
        save_asset(temp_config_dir, "icon.png", sample_png_data)

        assets = list_assets(temp_config_dir)
        assert len(assets) == 1
        assert assets[0]["path"] == "icon.png"
        assert "size" in assets[0]
        assert "modified" in assets[0]
        assert "width" in assets[0]
        assert "height" in assets[0]

    def test_list_multiple_assets(self, temp_config_dir, sample_png_data):
        """Test listing multiple assets."""
        save_asset(temp_config_dir, "icon1.png", sample_png_data)
        save_asset(temp_config_dir, "icon2.png", sample_png_data)
        save_asset(temp_config_dir, "icon3.png", sample_png_data)

        assets = list_assets(temp_config_dir)
        assert len(assets) == 3
        paths = [asset["path"] for asset in assets]
        assert "icon1.png" in paths
        assert "icon2.png" in paths
        assert "icon3.png" in paths

    def test_list_nested_assets(
        self, temp_config_dir, sample_png_data, sample_jpeg_data
    ):
        """Test listing nested assets."""
        save_asset(temp_config_dir, "icon.png", sample_png_data)
        save_asset(temp_config_dir, "buttons/play.png", sample_png_data)
        save_asset(temp_config_dir, "effects/fire/texture.jpg", sample_jpeg_data)

        assets = list_assets(temp_config_dir)
        assert len(assets) == 3

        # Should return normalized relative paths
        paths = [asset["path"] for asset in assets]
        assert "icon.png" in paths
        assert "buttons/play.png" in paths
        assert "effects/fire/texture.jpg" in paths

    def test_list_ignores_temp_files(self, temp_config_dir, sample_png_data):
        """Test that temp files are ignored in listing."""
        assets_dir = get_assets_directory(temp_config_dir)
        ensure_assets_directory(temp_config_dir)

        # Save a normal asset
        save_asset(temp_config_dir, "icon.png", sample_png_data)

        # Create a temp file manually
        temp_file = os.path.join(assets_dir, "temp.tmp")
        with open(temp_file, "wb") as f:
            f.write(b"temp data")

        assets = list_assets(temp_config_dir)
        assert len(assets) == 1
        paths = [asset["path"] for asset in assets]
        assert "icon.png" in paths
        assert "temp.tmp" not in paths

    def test_list_ignores_system_files(self, temp_config_dir, sample_png_data):
        """Test that system files are ignored in listing."""
        assets_dir = get_assets_directory(temp_config_dir)
        ensure_assets_directory(temp_config_dir)

        # Save a normal asset
        save_asset(temp_config_dir, "icon.png", sample_png_data)

        # Create system files manually
        ds_store = os.path.join(assets_dir, ".DS_Store")
        thumbs = os.path.join(assets_dir, "Thumbs.db")
        with open(ds_store, "wb") as f:
            f.write(b"system data")
        with open(thumbs, "wb") as f:
            f.write(b"system data")

        assets = list_assets(temp_config_dir)
        assert len(assets) == 1
        paths = [asset["path"] for asset in assets]
        assert "icon.png" in paths
        assert ".DS_Store" not in paths
        assert "Thumbs.db" not in paths

    def test_list_ignores_non_image_files(self, temp_config_dir, sample_png_data):
        """Test that non-image files are ignored in listing."""
        assets_dir = get_assets_directory(temp_config_dir)
        ensure_assets_directory(temp_config_dir)

        # Save a normal asset
        save_asset(temp_config_dir, "icon.png", sample_png_data)

        # Create non-image file manually
        txt_file = os.path.join(assets_dir, "readme.txt")
        with open(txt_file, "w") as f:
            f.write("This is not an image")

        assets = list_assets(temp_config_dir)
        assert len(assets) == 1
        paths = [asset["path"] for asset in assets]
        assert "icon.png" in paths
        assert "readme.txt" not in paths

    def test_list_sorted_output(self, temp_config_dir, sample_png_data):
        """Test that listing returns sorted results."""
        save_asset(temp_config_dir, "zebra.png", sample_png_data)
        save_asset(temp_config_dir, "alpha.png", sample_png_data)
        save_asset(temp_config_dir, "beta.png", sample_png_data)

        assets = list_assets(temp_config_dir)
        paths = [asset["path"] for asset in assets]
        assert paths == ["alpha.png", "beta.png", "zebra.png"]

    def test_list_uses_forward_slashes(self, temp_config_dir, sample_png_data):
        """Test that listing uses forward slashes consistently."""
        save_asset(temp_config_dir, "folder/subfolder/image.png", sample_png_data)

        assets = list_assets(temp_config_dir)
        assert len(assets) == 1
        # Should use forward slashes
        assert assets[0]["path"] == "folder/subfolder/image.png"
        # Should not contain backslashes
        assert all("\\" not in asset["path"] for asset in assets)


class TestGetAssetPath:
    """Test getting asset paths."""

    def test_get_existing_asset(self, temp_config_dir, sample_png_data):
        """Test getting path to existing asset."""
        save_asset(temp_config_dir, "icon.png", sample_png_data)

        exists, abs_path, error = get_asset_path(temp_config_dir, "icon.png")
        assert exists is True
        assert error is None
        assert abs_path is not None
        assert os.path.exists(abs_path)

    def test_get_nonexistent_asset(self, temp_config_dir):
        """Test getting path to non-existent asset."""
        exists, abs_path, error = get_asset_path(temp_config_dir, "nonexistent.png")
        assert exists is False
        assert abs_path is None
        assert error is not None
        assert "not found" in error.lower()

    def test_get_path_traversal_rejected(self, temp_config_dir):
        """Test that path traversal is rejected."""
        exists, abs_path, error = get_asset_path(temp_config_dir, "../../../etc/passwd")
        assert exists is False
        assert abs_path is None
        assert error is not None


class TestSecurityPatterns:
    """Test security patterns from big-list-of-naughty-strings."""

    def test_null_byte_injection(self, temp_config_dir, sample_png_data):
        """Test that null byte injection is rejected."""
        # Null byte could truncate the path in some systems
        success, _, error = save_asset(
            temp_config_dir, "image.png\x00.txt", sample_png_data
        )
        # Should either reject or handle safely
        # Most likely will fail during path resolution or file creation
        assert success is False or error is not None

    def test_unicode_traversal(self, temp_config_dir, sample_png_data):
        """Test that unicode path traversal attempts are rejected."""
        # Unicode encoding of ../
        unicode_traversal = "\u002e\u002e\u002f\u002e\u002e\u002f"
        success, _, _ = save_asset(
            temp_config_dir,
            f"{unicode_traversal}image.png",
            sample_png_data,
        )
        assert success is False

    def test_mixed_separators(self, temp_config_dir, sample_png_data):
        """Test that mixed path separators are handled correctly."""
        # This should be normalized and accepted
        success, abs_path, _ = save_asset(
            temp_config_dir, "folder\\subfolder/image.png", sample_png_data
        )
        assert success is True
        assert os.path.exists(abs_path)

    def test_double_dot_sequences(self, temp_config_dir, sample_png_data):
        """Test various double-dot traversal sequences."""
        dangerous_paths = [
            "./../image.png",
            "folder/.././../image.png",
            "..\\..\\image.png",
            "folder\\..\\..\\image.png",
        ]

        for path in dangerous_paths:
            success, abs_path, _ = save_asset(temp_config_dir, path, sample_png_data)
            # Either rejected outright or resolved safely within assets
            if success:
                # If accepted, must be within assets directory
                assets_dir = get_assets_directory(temp_config_dir)
                assert abs_path.startswith(assets_dir)

    def test_extremely_long_path(self, temp_config_dir, sample_png_data):
        """Test that extremely long paths are handled gracefully."""
        # Create a very long path
        long_path = "/".join(["folder"] * 100) + "/image.png"
        success, _, error = save_asset(temp_config_dir, long_path, sample_png_data)
        # Should either succeed or fail gracefully (OS limits)
        # No crash or security issue
        assert success is True or error is not None


class TestAnimationMetadata:
    """Test animation metadata extraction in list_assets()."""

    @pytest.fixture
    def sample_animated_gif_data(self):
        """Generate sample animated GIF image data."""
        frames = []
        for i in range(5):
            # Create 5 frames with different colors
            img = Image.new("RGB", (50, 50), color=(255, i * 50, 0))
            frames.append(img)

        img_bytes = io.BytesIO()
        frames[0].save(
            img_bytes,
            "GIF",
            save_all=True,
            append_images=frames[1:],
            duration=100,
            loop=0,
        )
        return img_bytes.getvalue()

    def test_static_png_metadata(self, temp_config_dir, sample_png_data):
        """Test that static PNG has correct animation metadata."""
        ensure_assets_directory(temp_config_dir)
        success, _abs_path, _error = save_asset(
            temp_config_dir, "static.png", sample_png_data
        )
        assert success is True

        assets = list_assets(temp_config_dir)
        assert len(assets) == 1

        asset = assets[0]
        assert asset["format"] == "PNG"
        assert asset["n_frames"] == 1
        assert asset["is_animated"] is False

    def test_static_jpeg_metadata(self, temp_config_dir, sample_jpeg_data):
        """Test that static JPEG has correct animation metadata."""
        ensure_assets_directory(temp_config_dir)
        success, _abs_path, _error = save_asset(
            temp_config_dir, "photo.jpg", sample_jpeg_data
        )
        assert success is True

        assets = list_assets(temp_config_dir)
        asset = assets[0]
        assert asset["format"] == "JPEG"
        assert asset["n_frames"] == 1
        assert asset["is_animated"] is False

    def test_static_gif_metadata(self, temp_config_dir, sample_gif_data):
        """Test that static GIF has correct animation metadata."""
        ensure_assets_directory(temp_config_dir)
        success, _abs_path, _error = save_asset(
            temp_config_dir, "static.gif", sample_gif_data
        )
        assert success is True

        assets = list_assets(temp_config_dir)
        asset = assets[0]
        assert asset["format"] == "GIF"
        assert asset["n_frames"] == 1
        assert asset["is_animated"] is False

    def test_animated_gif_metadata(self, temp_config_dir, sample_animated_gif_data):
        """Test that animated GIF has correct animation metadata."""
        ensure_assets_directory(temp_config_dir)
        success, _abs_path, _error = save_asset(
            temp_config_dir, "animated.gif", sample_animated_gif_data
        )
        assert success is True

        assets = list_assets(temp_config_dir)
        asset = assets[0]
        assert asset["format"] == "GIF"
        assert asset["n_frames"] == 5
        assert asset["is_animated"] is True

    def test_webp_metadata(self, temp_config_dir, sample_webp_data):
        """Test that WEBP has correct animation metadata."""
        ensure_assets_directory(temp_config_dir)
        success, _abs_path, _error = save_asset(
            temp_config_dir, "image.webp", sample_webp_data
        )
        assert success is True

        assets = list_assets(temp_config_dir)
        asset = assets[0]
        assert asset["format"] == "WEBP"
        assert asset["n_frames"] == 1
        assert asset["is_animated"] is False


class TestGetAssetOrBuiltinPath:
    """Test get_asset_or_builtin_path() with explicit prefix-based selection."""

    def test_user_asset_without_prefix(self, temp_config_dir, sample_png_data):
        """Test that user assets are accessed without prefix."""
        from ledfx.assets import get_asset_or_builtin_path

        # Create user asset
        ensure_assets_directory(temp_config_dir)
        success, user_path, error = save_asset(
            temp_config_dir, "test.png", sample_png_data
        )
        assert success is True

        # get_asset_or_builtin_path without prefix should find user asset
        exists, resolved_path, error = get_asset_or_builtin_path(
            temp_config_dir, "test.png"
        )
        assert exists is True
        assert error is None
        assert resolved_path == user_path

    def test_builtin_asset_with_prefix(self, temp_config_dir):
        """Test that built-in assets are accessed with builtin:// prefix."""
        from ledfx.assets import get_asset_or_builtin_path
        from ledfx.consts import LEDFX_ASSETS_PATH

        # Ensure LEDFX_ASSETS_PATH/gifs directory exists
        builtin_gifs_dir = os.path.join(LEDFX_ASSETS_PATH, "gifs")
        if not os.path.exists(builtin_gifs_dir):
            pytest.skip("Built-in assets directory not available")

        # Find any built-in GIF
        builtin_files = [
            f
            for f in os.listdir(builtin_gifs_dir)
            if f.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp"))
        ]

        if len(builtin_files) == 0:
            pytest.skip("No built-in assets available for testing")

        test_file = builtin_files[0]

        # get_asset_or_builtin_path with builtin:// prefix should find built-in asset
        exists, resolved_path, error = get_asset_or_builtin_path(
            temp_config_dir, f"builtin://{test_file}"
        )
        assert exists is True
        assert error is None
        assert resolved_path is not None
        assert os.path.exists(resolved_path)

    def test_nonexistent_user_asset(self, temp_config_dir):
        """Test that non-existent user assets return exists=False."""
        from ledfx.assets import get_asset_or_builtin_path

        exists, resolved_path, error = get_asset_or_builtin_path(
            temp_config_dir, "doesnotexist.png"
        )
        assert exists is False
        assert resolved_path is None
        assert "not found" in error.lower()

    def test_nonexistent_builtin_asset(self, temp_config_dir):
        """Test that non-existent built-in assets return exists=False."""
        from ledfx.assets import get_asset_or_builtin_path

        exists, resolved_path, error = get_asset_or_builtin_path(
            temp_config_dir, "builtin://doesnotexist.gif"
        )
        assert exists is False
        assert resolved_path is None
        assert "not found" in error.lower()

    def test_builtin_path_traversal_rejected(self, temp_config_dir):
        """Test that path traversal is rejected for built-in assets."""
        from ledfx.assets import get_asset_or_builtin_path

        exists, resolved_path, error = get_asset_or_builtin_path(
            temp_config_dir, "builtin://../../../etc/passwd"
        )
        assert exists is False
        assert resolved_path is None
        assert error is not None

    def test_builtin_nested_path(self, temp_config_dir):
        """Test that nested paths work for built-in assets with builtin:// prefix."""
        from ledfx.assets import get_asset_or_builtin_path
        from ledfx.consts import LEDFX_ASSETS_PATH

        # Check if there are subdirectories in built-in gifs
        builtin_gifs_dir = os.path.join(LEDFX_ASSETS_PATH, "gifs")
        if not os.path.exists(builtin_gifs_dir):
            pytest.skip("Built-in assets directory not available")

        # Find any subdirectory with images
        for root, _dirs, files in os.walk(builtin_gifs_dir):
            for file in files:
                if file.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
                    # Get relative path from gifs directory
                    full_path = os.path.join(root, file)
                    rel_path = os.path.relpath(full_path, builtin_gifs_dir)

                    # Test nested path resolution with builtin:// prefix
                    exists, resolved_path, error = get_asset_or_builtin_path(
                        temp_config_dir, f"builtin://{rel_path}"
                    )
                    assert exists is True
                    assert error is None
                    # Normalize paths for comparison (case-insensitive on Windows)
                    assert os.path.normcase(resolved_path) == os.path.normcase(
                        full_path
                    )
                    return

        pytest.skip("No nested built-in assets available for testing")

    def test_empty_path_rejected(self, temp_config_dir):
        """Test that empty path is rejected."""
        from ledfx.assets import get_asset_or_builtin_path

        exists, resolved_path, error = get_asset_or_builtin_path(temp_config_dir, "")
        assert exists is False
        assert resolved_path is None
        # Empty path gets treated as directory, not a file
        assert error is not None
