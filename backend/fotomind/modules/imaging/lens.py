"""Lens profile correction for the LibRaw engine (EPIC 6.9): Lensfun distortion, transverse
chromatic aberration (colour fringing) and vignetting.

The camera body, lens, focal length and aperture come from the original's EXIF. The models are
radially symmetric, so they apply to half-size decodes and camera-rotated images alike. The
image is scaled automatically so the corrected frame has no empty corners.
"""

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

STRIP_ROWS = 256


@dataclass(frozen=True)
class LensExif:
    make: str
    model: str
    lens: str
    focal_mm: float
    aperture: float


def _ratio(value: Any) -> float | None:
    if isinstance(value, list):
        value = value[0] if value else None
    if value is None:
        return None
    try:
        out = float(value.num) / float(value.den) if hasattr(value, "den") else float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return out if out > 0 else None


def read_lens_exif(path: Path) -> LensExif | None:
    import exifread

    try:
        with path.open("rb") as fh:
            tags = exifread.process_file(fh, details=False)
    except Exception:  # exifread raises assorted errors on unknown containers
        return None

    def text(name: str) -> str:
        return str(tags.get(name, "")).strip().strip("\x00")

    make, model, lens = text("Image Make"), text("Image Model"), text("EXIF LensModel")
    focal = _ratio(getattr(tags.get("EXIF FocalLength"), "values", None))
    aperture = _ratio(getattr(tags.get("EXIF FNumber"), "values", None))
    if not (make and model and lens and focal):
        return None
    # Aperture only shapes vignetting; a manual lens without EXIF aperture gets a mid value.
    return LensExif(make, model, lens, focal, aperture or 8.0)


@lru_cache(maxsize=1)
def _database() -> Any:
    import lensfunpy

    return lensfunpy.Database()


@lru_cache(maxsize=32)
def find_profile(make: str, model: str, lens: str) -> tuple[Any, Any] | None:
    """(camera, lens) Lensfun profiles, best match first; None when either is unknown."""
    db = _database()
    cameras = db.find_cameras(make, model)
    if not cameras:
        return None
    lenses = db.find_lenses(cameras[0], None, lens)
    return (cameras[0], lenses[0]) if lenses else None


def lensfun_version() -> str | None:
    try:
        import lensfunpy
    except ImportError:
        return None
    return ".".join(str(p) for p in lensfunpy.lensfun_version[:3])


def _remap(img: np.ndarray, coords: np.ndarray) -> np.ndarray:
    """Bilinear sample of each channel at per-channel (x, y) source coordinates."""
    h, w = img.shape[:2]
    out = np.empty((*coords.shape[:2], 3), dtype=np.float32)
    for c in range(3):
        x = np.clip(coords[:, :, c, 0], 0, w - 1)
        y = np.clip(coords[:, :, c, 1], 0, h - 1)
        x0 = np.minimum(x.astype(np.int32), w - 2) if w > 1 else np.zeros_like(x, np.int32)
        y0 = np.minimum(y.astype(np.int32), h - 2) if h > 1 else np.zeros_like(y, np.int32)
        fx, fy = x - x0, y - y0
        x1, y1 = np.minimum(x0 + 1, w - 1), np.minimum(y0 + 1, h - 1)
        ch = img[:, :, c]
        top = ch[y0, x0] * (1 - fx) + ch[y0, x1] * fx
        bottom = ch[y1, x0] * (1 - fx) + ch[y1, x1] * fx
        out[:, :, c] = top * (1 - fy) + bottom * fy
    return out


def correct_lens(linear: np.ndarray, source: Path) -> tuple[np.ndarray, list[str]]:
    """Lens-corrected copy of ``linear`` (never modified) and warnings when nothing applied."""
    try:
        import lensfunpy
    except ImportError:
        return linear, ["Lens correction needs lensfunpy on the PC worker; not applied."]
    exif = read_lens_exif(source)
    if exif is None:
        return linear, ["No lens information in the photo's EXIF; lens correction skipped."]
    profile = find_profile(exif.make, exif.model, exif.lens)
    if profile is None:
        return linear, [
            f"No Lensfun profile for {exif.make} {exif.model} + {exif.lens}; "
            "lens correction skipped."
        ]
    camera, lens = profile
    missing = [
        name
        for name, calib in (
            ("distortion", lens.calib_distortion),
            ("vignetting", lens.calib_vignetting),
            ("colour fringing", lens.calib_tca),
        )
        if not calib
    ]
    notes = (
        [f"Lensfun has no {'/'.join(missing)} data for {lens.maker} {lens.model}."]
        if missing
        else []
    )
    h, w = linear.shape[:2]
    flags = (
        lensfunpy.ModifyFlags.VIGNETTING
        | lensfunpy.ModifyFlags.TCA
        | lensfunpy.ModifyFlags.DISTORTION
        | lensfunpy.ModifyFlags.SCALE
    )
    modifier = lensfunpy.Modifier(lens, camera.crop_factor, w, h)
    modifier.initialize(exif.focal_mm, exif.aperture, pixel_format=np.float32, flags=flags)

    img = np.array(linear, dtype=np.float32, order="C", copy=True)
    modifier.apply_color_modification(img)
    out = np.empty_like(img)
    for y0 in range(0, h, STRIP_ROWS):
        rows = min(STRIP_ROWS, h - y0)
        coords = modifier.apply_subpixel_geometry_distortion(0, y0, w, rows)
        if coords is None:  # no distortion/TCA calibration: vignetting only
            return img, notes
        out[y0 : y0 + rows] = _remap(img, coords)
    return out, notes
