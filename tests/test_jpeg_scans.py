"""A JPEG can be saved in many passes over the picture, its scans, and each one takes
time to decode. LedFx looks how many there are before it decodes one."""

import io
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PIL import Image, ImageFile

from ledfx.assets import save_asset
from ledfx.effect_builder.pictures import decode_picture
from ledfx.effects.utils.image_asset import load_image
from ledfx.images import ThumbnailOptions, make_and_cache_thumbnail
from ledfx.nowplaying.providers.sendspin import SendspinNowPlayingProvider
from ledfx.utilities.gradient_extraction import extract_gradient_metadata
from ledfx.utilities.security_utils import (
    MAX_JPEG_SCANS,
    TooManyScans,
    refuse_too_many_scans,
    validate_pil_image,
)
from tests.test_utilities.jpegs import START_OF_SCAN, jpeg_with_scans

TOO_MANY = jpeg_with_scans(MAX_JPEG_SCANS + 1)


@pytest.fixture
def nothing_is_decoded(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    load = MagicMock(side_effect=AssertionError("it was decoded"))
    monkeypatch.setattr(ImageFile.ImageFile, "load", load)
    return load


def test_as_many_scans_as_the_limit_are_taken() -> None:
    with Image.open(io.BytesIO(jpeg_with_scans(MAX_JPEG_SCANS))) as image:
        assert validate_pil_image(image)
        assert image.getpixel((0, 0)) == (254, 0, 0)


def test_looking_at_a_picture_leaves_the_place_in_its_file() -> None:
    file = io.BytesIO(jpeg_with_scans(10))
    with Image.open(file) as image:
        place = file.tell()
        refuse_too_many_scans(image)
        assert file.tell() == place


@pytest.mark.usefixtures("nothing_is_decoded")
def test_one_more_is_refused() -> None:
    with Image.open(io.BytesIO(TOO_MANY)) as image:
        assert not validate_pil_image(image)
        with pytest.raises(TooManyScans, match="takes very long to open"):
            refuse_too_many_scans(image)


def test_restart_markers_within_a_scan_hide_no_other() -> None:
    """Such a marker has no length after it, but data."""
    file = jpeg_with_scans(MAX_JPEG_SCANS + 1, restart_marker_blocks=1)
    assert b"\xff\xd0" in file
    with Image.open(io.BytesIO(file)) as image, pytest.raises(TooManyScans):
        refuse_too_many_scans(image)


def test_a_marker_without_a_meaning_hides_no_scan() -> None:
    """What follows it is no length either."""
    # Before the second scan: Pillow itself reads what stands before the first.
    second = TOO_MANY.index(START_OF_SCAN, TOO_MANY.index(START_OF_SCAN) + 1)
    file = TOO_MANY[:second] + b"\xff\x02\xff\xff" + TOO_MANY[second:]
    with Image.open(io.BytesIO(file)) as image, pytest.raises(TooManyScans):
        refuse_too_many_scans(image)


@pytest.mark.parametrize("mode", ["RGB", "L", "CMYK"])
@pytest.mark.parametrize("progressive", [True, False])
def test_what_programs_make_is_below_the_limit(
    mode: str, progressive: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = io.BytesIO()
    Image.new(mode, (64, 64)).save(data, "JPEG", progressive=progressive)
    monkeypatch.setattr("ledfx.utilities.security_utils.MAX_JPEG_SCANS", 18)
    with Image.open(data) as image:
        refuse_too_many_scans(image)


def test_only_the_scans_of_the_picture_itself_count() -> None:
    """Not those of the small picture that a camera puts in its notes, nor of a second
    picture after the first."""
    data = io.BytesIO()
    notes = b"Exif\0\0" + b"\xff\xda" * (MAX_JPEG_SCANS + 1)
    Image.new("RGB", (32, 16)).save(data, "JPEG", exif=notes)
    # Zeros between the two, or the start of the second would be read as a length.
    for file in (data.getvalue(), data.getvalue() + b"\0\0" + TOO_MANY):
        with Image.open(io.BytesIO(file)) as image:
            refuse_too_many_scans(image)


@pytest.mark.parametrize("cut_at", range(0, 700, 7))
def test_a_file_that_breaks_off_is_no_trouble(cut_at: int) -> None:
    with Image.open(io.BytesIO(jpeg_with_scans(10))) as image:
        image.fp = io.BytesIO(TOO_MANY[:cut_at])
        refuse_too_many_scans(image)


# ---- where pictures come in, and where they are opened


@pytest.mark.usefixtures("nothing_is_decoded")
def test_v1_refuses_the_upload(tmp_path: Path) -> None:
    saved, _path, error = save_asset(str(tmp_path), "photo.jpg", TOO_MANY)
    assert not saved
    assert error == "Image validation failed (invalid format or dimensions)"
    assert not list((tmp_path / "assets").glob("*"))


@pytest.mark.usefixtures("nothing_is_decoded")
def test_a_file_in_the_folder_gets_no_thumbnail(tmp_path: Path) -> None:
    path = tmp_path / "photo.jpg"
    path.write_bytes(TOO_MANY)
    options = ThumbnailOptions(16, "max", animated=True)
    with pytest.raises(TooManyScans):
        make_and_cache_thumbnail(str(path), options, None, "photo.jpg", replace=False)


def test_its_colours_are_not_worked_out(
    nothing_is_decoded: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    found = extract_gradient_metadata(io.BytesIO(TOO_MANY))
    assert [(r.getMessage(), r.exc_info) for r in caplog.records] == [
        ("No colours of a JPEG with too many scans", None)
    ]
    assert found["metadata"]["pattern"] == "fallback"
    nothing_is_decoded.assert_not_called()


def test_an_effect_shows_its_own_picture_instead(tmp_path: Path) -> None:
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "photo.jpg").write_bytes(TOO_MANY)
    own = tmp_path / "own.png"
    Image.new("RGB", (4, 4), "lime").save(own)
    loaded = load_image("photo.jpg", str(own), str(tmp_path))
    assert loaded.is_fallback
    loaded.close()


@pytest.mark.usefixtures("nothing_is_decoded")
def test_a_built_effect_says_why_it_has_no_picture() -> None:
    with pytest.raises(TooManyScans, match="Save it again"):
        decode_picture(io.BytesIO(TOO_MANY))


@pytest.mark.usefixtures("nothing_is_decoded")
def test_a_cover_from_a_sendspin_server_is_left_out() -> None:
    service = MagicMock()
    assert SendspinNowPlayingProvider._prepare(service, TOO_MANY, None, None) is None
    service.prepare_artwork.assert_not_called()
