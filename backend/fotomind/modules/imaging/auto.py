"""Auto develop (EPIC 6.10): per-photo starting settings, like Lightroom's "Auto".

Works on a small scene-linear copy of the original (as-shot white balance) and measures the
output of the real tone pipeline, so the result is what the engine will actually render.
Corrections are deliberately partial: a sunset should stay warm and a night shot dark, only
less so. Already-rendered files (phone JPEGs) get half-strength corrections. Colour is lifted
with vibrance (muted colours first, skin spared); RAW files also get capture sharpening and
noise reduction scaled by ISO (EPIC 6.12), which phone JPEGs already have baked in.
"""

import math
from pathlib import Path

import numpy as np

from fotomind.modules.editing.settings import DevelopSettings
from fotomind.modules.imaging.pipeline import _LUMA, apply_tone

ANALYSIS_PX = 512
TARGET_MEDIAN = 0.42
EXPOSURE_STRENGTH = 0.7
WB_STRENGTH = 0.6
MAX_WB_SHIFT = 25.0
TARGET_SPREAD = 0.78
RAW_SHARPEN = {"sharpen_amount": 25.0, "sharpen_radius": 1.0, "sharpen_masking": 15.0}
RAW_COLOR_NR = 25.0
# (ISO, luminance noise reduction): interpolated, flat beyond the ends.
ISO_NOISE_REDUCTION = ((800, 0.0), (1600, 10.0), (3200, 20.0), (6400, 35.0), (12800, 50.0))


def noise_reduction_for_iso(iso: float | None) -> float:
    if not iso:
        return 0.0
    xs = [math.log2(i) for i, _ in ISO_NOISE_REDUCTION]
    ys = [v for _, v in ISO_NOISE_REDUCTION]
    return float(round(np.interp(math.log2(iso), xs, ys)))


def read_iso(path: Path) -> float | None:
    """ISO from EXIF (exifread, worker only); None when absent or unreadable."""
    import exifread

    try:
        with path.open("rb") as fh:
            tags = exifread.process_file(fh, details=False)
    except Exception:  # exifread raises assorted errors on unknown containers
        return None
    tag = tags.get("EXIF ISOSpeedRatings") or tags.get("EXIF PhotographicSensitivity")
    values = getattr(tag, "values", None)
    try:
        iso = float(values[0] if isinstance(values, list | tuple) else values)  # type: ignore[arg-type]
    except (TypeError, ValueError, IndexError):
        return None
    return iso if iso > 0 else None


def _sample(linear: np.ndarray) -> np.ndarray:
    step = max(1, math.ceil(max(linear.shape[:2]) / ANALYSIS_PX))
    return np.ascontiguousarray(linear[::step, ::step, :3], dtype=np.float32)


def _luma(pixels: np.ndarray) -> np.ndarray:
    return (pixels @ _LUMA).ravel()


def estimate_white_balance(linear: np.ndarray) -> tuple[float, float]:
    """Relative (temperature, tint) that neutralise near-grey mid-tones; (0, 0) when the scene
    has too few neutral candidates to judge (e.g. a strongly coloured subject)."""
    px = linear.reshape(-1, 3)
    lum = px @ _LUMA
    lo, hi = np.percentile(lum, [20, 97])
    lit = px[(lum > lo) & (lum < hi) & np.all(px > 1e-4, axis=1)]
    if len(lit) < 100:
        return 0.0, 0.0
    # Near-neutral pixels: channels within ~35% of each other.
    spread = lit.max(axis=1) / lit.min(axis=1)
    grey = lit[spread < 1.35]
    if len(grey) < max(100, 0.03 * len(px)):
        return 0.0, 0.0
    r, g, b = (float(v) for v in grey.mean(axis=0))
    # Inverse of pipeline._temperature_tint_gains: gains r=e^{.35t}, g=e^{-.25m}, b=e^{-.35t}.
    temperature = 100 * math.log(b / r) / 0.7
    tint = -100 * math.log(math.sqrt(r * b) / g) / 0.25
    clamp = lambda v: max(-MAX_WB_SHIFT, min(MAX_WB_SHIFT, WB_STRENGTH * v))  # noqa: E731
    return clamp(temperature), clamp(tint)


def _render(sample: np.ndarray, settings: DevelopSettings, raw: bool) -> np.ndarray:
    return apply_tone(sample, settings, scene_referred=raw)


def _median_luma(sample: np.ndarray, settings: DevelopSettings, raw: bool) -> float:
    return float(np.median(_luma(_render(sample, settings, raw))))


def _solve_exposure(sample: np.ndarray, base: DevelopSettings, raw: bool) -> float:
    current = _median_luma(sample, base, raw)
    target = current + EXPOSURE_STRENGTH * (TARGET_MEDIAN - current)
    limit = 2.5 if raw else 1.0
    lo, hi = -limit, limit
    for _ in range(14):
        mid = (lo + hi) / 2
        if _median_luma(sample, base.model_copy(update={"exposure": mid}), raw) < target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


# What "Auto" decides; applying it to an edit replaces these and keeps everything else
# (crop, curves, black & white, effects...).
AUTO_FIELDS = (
    "white_balance",
    "temperature",
    "tint",
    "exposure",
    "contrast",
    "highlights",
    "shadows",
    "whites",
    "blacks",
    "saturation",
    "vibrance",
    "sharpen_amount",
    "sharpen_radius",
    "sharpen_masking",
    "noise_reduction",
    "color_noise_reduction",
)


def auto_settings(linear: np.ndarray, *, raw: bool, iso: float | None = None) -> DevelopSettings:
    """Starting recipe for one photo from its scene-linear pixels (any size)."""
    sample = _sample(linear)
    strength = 1.0 if raw else 0.5
    temperature, tint = estimate_white_balance(sample)
    settings = DevelopSettings(
        temperature=float(round(temperature * strength)), tint=float(round(tint * strength))
    )

    exposure = _solve_exposure(sample, settings, raw) * strength
    settings = settings.model_copy(update={"exposure": round(exposure * 20) / 20})

    lum = _luma(_render(sample, settings, raw))
    clipped = float(np.mean(lum > 0.97))
    crushed = float(np.mean(lum < 0.04))
    highlights = -min(60.0, 60 * math.sqrt(clipped / 0.05)) if clipped > 0.002 else 0.0
    shadows = min(40.0, 40 * math.sqrt(crushed / 0.2)) if crushed > 0.01 else 0.0
    settings = settings.model_copy(
        update={
            "highlights": float(round(highlights * strength)),
            "shadows": float(round(shadows * strength)),
        }
    )

    p = _render(sample, settings, raw)
    lo, hi = np.percentile(_luma(p), [5, 95])
    contrast = max(-15.0, min(25.0, 100 * (TARGET_SPREAD - float(hi - lo))))
    chroma = float(np.mean(p.max(axis=-1) - p.min(axis=-1)))
    vibrance = max(0.0, min(30.0, 220 * (0.15 - chroma)))
    update: dict[str, float] = {
        "contrast": float(round(contrast * strength)),
        "vibrance": float(round(vibrance * strength)),
    }
    if raw:
        update |= RAW_SHARPEN
        update["noise_reduction"] = noise_reduction_for_iso(iso)
        update["color_noise_reduction"] = RAW_COLOR_NR
    return settings.model_copy(update=update)
