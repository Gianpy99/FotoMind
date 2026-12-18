"""Encode rendered pixels to delivery formats with an embedded sRGB profile (DEV-006/007)."""

import io
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

import numpy as np

ExportFormat = Literal["jpeg", "tiff"]


@dataclass(frozen=True)
class Encoded:
    data: bytes
    format: ExportFormat
    bit_depth: int
    quality: int | None
    width: int
    height: int
    colour_space: str = "sRGB"

    @property
    def extension(self) -> str:
        return ".jpg" if self.format == "jpeg" else ".tif"


@lru_cache(maxsize=1)
def srgb_icc_profile() -> bytes:
    from PIL import ImageCms

    profile = ImageCms.createProfile("sRGB")
    return ImageCms.ImageCmsProfile(profile).tobytes()


def quantise(pixels: np.ndarray, bit_depth: int) -> np.ndarray:
    peak = 255 if bit_depth == 8 else 65535
    dtype = np.uint8 if bit_depth == 8 else np.uint16
    return (np.clip(pixels, 0, 1) * peak + 0.5).astype(dtype)


def encode_jpeg(pixels: np.ndarray, quality: int = 92) -> Encoded:
    from PIL import Image

    image = Image.fromarray(quantise(pixels, 8), mode="RGB")
    buffer = io.BytesIO()
    image.save(
        buffer,
        "JPEG",
        quality=quality,
        optimize=True,
        progressive=True,
        subsampling=0 if quality >= 90 else 2,
        icc_profile=srgb_icc_profile(),
    )
    return Encoded(buffer.getvalue(), "jpeg", 8, quality, image.width, image.height)


def encode_thumbnail(pixels: np.ndarray, max_px: int, quality: int = 82) -> Encoded:
    """A small sRGB JPEG whose long edge is at most ``max_px`` (Library tiles)."""
    from PIL import Image

    image = Image.fromarray(quantise(pixels, 8), mode="RGB")
    image.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=quality, optimize=True, icc_profile=srgb_icc_profile())
    return Encoded(buffer.getvalue(), "jpeg", 8, quality, image.width, image.height)


def encode_tiff(pixels: np.ndarray, bit_depth: int = 16) -> Encoded:
    import tifffile

    if bit_depth not in (8, 16):
        raise ValueError("TIFF bit depth must be 8 or 16")
    data = quantise(pixels, bit_depth)
    buffer = io.BytesIO()
    tifffile.imwrite(
        buffer,
        data,
        photometric="rgb",
        compression="zlib",
        predictor=True,
        metadata=None,
        extratags=[(34675, "B", len(srgb_icc_profile()), srgb_icc_profile(), True)],
    )
    return Encoded(buffer.getvalue(), "tiff", bit_depth, None, data.shape[1], data.shape[0])


def encode(
    pixels: np.ndarray, fmt: ExportFormat, *, bit_depth: int = 8, quality: int = 92
) -> Encoded:
    if fmt == "jpeg":
        return encode_jpeg(pixels, quality)
    return encode_tiff(pixels, bit_depth)
