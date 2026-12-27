"""Rebuildable still-image features for visual ranking, without subject inference."""

from io import BytesIO
from math import sqrt
from typing import NamedTuple

from PIL import Image, ImageOps, __version__ as pillow_version

METHOD = f"rgb-grid-v1/Pillow-{pillow_version}"
_FORMATS = ("JPEG", "PNG", "WEBP", "GIF", "BMP")
_SIDE = 16


class Picture(NamedTuple):
    aspect: float
    grid: bytes
    palette: bytes


def _raster(content: bytes, *, preview=False):
    """Normalize orientation and render transparency against the same white matte."""
    try:
        with Image.open(BytesIO(content), formats=_FORMATS) as source:
            if source.width * source.height > 40_000_000:
                raise ValueError("图像超过四千万像素")
            if getattr(source, "is_animated", False):
                raise ValueError("仅支持静态图片")
            # An otherwise decodable PNG can still have a broken final chunk.
            if source.format == "PNG":
                with Image.open(BytesIO(content), formats=("PNG",)) as png:
                    png.verify()
            ImageOps.exif_transpose(source, in_place=True)
            aspect = source.width / source.height
            if preview:
                source.thumbnail((128, 128))
                rgba = source.convert("RGBA")
            else:
                rgba = source.convert("RGBA").resize((_SIDE, _SIDE), Image.Resampling.BILINEAR)
    except ValueError:
        raise
    except Exception as error:
        # Pillow's decoders expose different exceptions for malformed input.
        raise ValueError("无法读取静态图片") from error

    grid = Image.new("RGB", rgba.size, "white")
    grid.paste(rgba, mask=rgba)
    return aspect, grid


def thumbnail(content: bytes) -> bytes:
    """Use a new pixel surface so the original metadata stays with the source file."""
    _, image = _raster(content, preview=True)
    result = BytesIO()
    image.save(result, format="JPEG", quality=81)
    return result.getvalue()


def describe(content: bytes) -> Picture:
    aspect, grid = _raster(content)
    # Sorted projections compare distributions without hard histogram bin edges.
    # Include channel differences to distinguish e.g. red/green from yellow/black.
    rgb = grid.tobytes()
    channels = [rgb[i::3] for i in range(3)]
    palette = b"".join(bytes(sorted(channel)) for channel in channels)
    for i in range(3):
        pairs = zip(channels[i], channels[(i + 1) % 3])
        palette += bytes(sorted((a - b + 255) // 2 for a, b in pairs))
    return Picture(aspect, rgb, palette)


def compare(left: Picture, right: Picture) -> dict[str, float]:
    """Higher is closer. Scores rank visual candidates and do not establish identity."""
    color_error = sum((a - b) ** 2 for a, b in zip(left.palette, right.palette))
    colors = 1 / (1 + color_error / (len(left.palette) * 45**2))

    # Compare centered RGB patterns, normalizing by their pooled contrast.
    # A noise floor keeps compression artifacts on flat backgrounds small.
    energy = 0
    error = 0
    for i in range(3):
        x, y = left.grid[i::3], right.grid[i::3]
        n = len(x)
        sx, sy = sum(x), sum(y)
        energy += sum(a * a + b * b for a, b in zip(x, y)) - (sx * sx + sy * sy) / n
        error += sum((a - b) ** 2 for a, b in zip(x, y)) - (sx - sy) ** 2 / n
    distance = sqrt(error / (energy + len(left.grid) * 12**2))
    aspect = min(left.aspect, right.aspect) / max(left.aspect, right.aspect)
    layout = max(0.0, 1 - distance) * sqrt(aspect)
    return {"score": 0.4 * colors + 0.6 * layout, "colors": colors, "layout": layout}
