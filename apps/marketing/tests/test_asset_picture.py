"""Synthetic stills only. No credentials, files, model, or running service."""

from io import BytesIO
from struct import pack
from zlib import crc32

from PIL import Image, ImageDraw, ImageFilter, ImageOps
import pytest

from easel.asset_picture import METHOD, compare, describe


def encoded(image, codec="PNG", **params):
    stream = BytesIO()
    image.save(stream, format=codec, **params)
    return stream.getvalue()


def scene():
    image = Image.new("RGB", (320, 200), "#faf5e7")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 154, 319, 199), fill="#634734")
    draw.ellipse((190, 48, 282, 140), fill="#ffbe20")
    draw.rounded_rectangle((50, 28, 114, 170), 15, fill="#236180")
    draw.rectangle((55, 76, 109, 101), fill="white")
    return image


def test_rank_near_copies_above_rearranged_palette_and_other_content():
    image = scene()
    source = describe(encoded(image))
    assert METHOD.startswith("rgb-grid-v1/")
    assert source == describe(encoded(image))
    assert hash(source) == hash(describe(encoded(image)))
    assert compare(source, source) == {"score": 1, "colors": 1, "layout": 1}
    rearranged = compare(source, describe(encoded(ImageOps.mirror(image))))
    other = compare(source, describe(encoded(Image.new("RGB", image.size, "purple"))))
    assert rearranged["colors"] > 0.99
    assert rearranged["layout"] < 0.65
    assert other["score"] < rearranged["score"] < 0.8

    for data in (
        encoded(image.resize((96, 60))),
        encoded(image.filter(ImageFilter.GaussianBlur(3))),
        encoded(image, "JPEG", quality=35),
    ):
        candidate = describe(data)
        result = compare(source, candidate)
        assert all(0 <= value <= 1 for value in result.values())
        assert result == compare(candidate, source)
        assert result["score"] >= 0.92


def test_palette_distinguishes_joint_colors_with_identical_channel_histograms():
    def halves(left, right):
        image = Image.new("RGB", (128, 128), left)
        image.paste(right, (64, 0, 128, 128))
        return describe(encoded(image))

    red_green = halves("red", "lime")
    yellow_black = halves("yellow", "black")
    assert compare(red_green, yellow_black)["colors"] < 0.7
    assert compare(red_green, halves("lime", "red"))["layout"] == 0


def test_flat_colors_aspect_and_hidden_rgb():
    white = describe(encoded(Image.new("RGB", (1, 1), "white")))
    black = describe(encoded(Image.new("RGB", (1, 1), "black")))
    wide = describe(encoded(Image.new("RGB", (64, 8), "white")))
    hidden = describe(encoded(Image.new("RGBA", (16, 16), (16, 32, 64, 0))))
    assert white == hidden
    assert compare(white, black)["score"] < 0.8
    assert compare(white, wide)["layout"] < 0.5


def test_exif_orientation_applies_to_geometry_and_pixels():
    image = scene()
    rotated = image.transpose(Image.Transpose.ROTATE_90)
    exif = Image.Exif()
    exif[274] = 6
    assert describe(encoded(rotated, exif=exif)) == describe(encoded(image))


@pytest.mark.parametrize("codec", ["PNG", "GIF", "WEBP"])
def test_animation_is_not_a_still(codec):
    image = scene()
    animation = encoded(image, codec, save_all=True, append_images=[ImageOps.mirror(image)])
    with pytest.raises(ValueError, match="静态"):
        describe(animation)


@pytest.mark.parametrize("codec", ["PNG", "JPEG", "WEBP", "GIF", "BMP"])
def test_supported_stills(codec):
    source = describe(encoded(scene()))
    assert compare(source, describe(encoded(scene(), codec)))["score"] >= 0.92


def test_invalid_unsupported_and_truncated():
    png = encoded(scene())
    for data in (b"", b"bad", encoded(scene(), "TIFF"), png[:100], png[:-15]):
        with pytest.raises(ValueError):
            describe(data)


def test_pixel_limit_before_decode():
    # Replace just the IHDR dimensions and checksum to avoid a large allocation.
    data = encoded(scene())
    header = data[12:16] + pack(">II", 8001, 5000) + data[24:29]
    oversized = data[:12] + header + pack(">I", crc32(header)) + data[33:]
    with pytest.raises(ValueError, match="四千万"):
        describe(oversized)
