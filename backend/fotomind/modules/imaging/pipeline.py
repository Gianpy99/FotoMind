"""FotoMind's reference development pipeline (pure NumPy, deterministic).

Input is scene-linear RGB (sRGB primaries, float32, >= 0) from a decoder; output is
sRGB-encoded 0..1. Order: geometry -> resize -> white balance -> exposure -> tone -> colour
-> finishing tools (``finishing.finish``; a no-op unless the recipe uses them).
With the default recipe an 8-bit source round-trips unchanged (within rounding). Scene-referred
sources (RAW) additionally get a fixed base look, like a camera's picture style.

Bump ``PIPELINE_VERSION`` whenever the output of an existing recipe changes (ADR-0004).
"""

import math

import numpy as np

from fotomind.modules.editing.settings import DevelopSettings

PIPELINE_VERSION = 2

# RAW base look (pipeline 2), tuned on real CR2/ARW files against the camera JPEGs: LibRaw's
# linear output sits ~1.3 EV below a camera rendering and has no tone curve.
RAW_BASELINE_EV = 1.3
RAW_BASE_CONTRAST = 0.2

_LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)


def srgb_to_linear(encoded: np.ndarray) -> np.ndarray:
    x = np.clip(encoded, 0, None, dtype=np.float32)
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4).astype(np.float32)


def linear_to_srgb(linear: np.ndarray) -> np.ndarray:
    x = np.clip(linear, 0, None, dtype=np.float32)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * x ** (1 / 2.4) - 0.055).astype(np.float32)


def _smoothstep(edge0: float, edge1: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - edge0) / (edge1 - edge0), 0, 1)
    return t * t * (3 - 2 * t)


def _per_channel(img: np.ndarray, fn) -> np.ndarray:  # type: ignore[no-untyped-def]
    from PIL import Image

    channels = [
        np.asarray(fn(Image.fromarray(np.ascontiguousarray(img[..., c], dtype=np.float32))))
        for c in range(3)
    ]
    return np.stack(channels, axis=-1).astype(np.float32)


def straighten_crop_factor(width: int, height: int, degrees: float) -> float:
    """Scale of the largest same-aspect rectangle that fits inside the rotated image."""
    theta = math.radians(abs(degrees))
    c, s = math.cos(theta), math.sin(theta)
    return min(width / (width * c + height * s), height / (width * s + height * c))


def apply_geometry(img: np.ndarray, settings: DevelopSettings) -> np.ndarray:
    if settings.rotate:
        img = np.rot90(img, k=-(settings.rotate // 90))
    if settings.flip_horizontal:
        img = img[:, ::-1]
    if settings.straighten:
        from PIL import Image

        h, w = img.shape[:2]
        angle = settings.straighten
        # PIL rotates counter-clockwise; recipes are clockwise-positive.
        img = _per_channel(
            np.ascontiguousarray(img),
            lambda ch: ch.rotate(-angle, resample=Image.Resampling.BICUBIC, expand=False),
        )
        k = straighten_crop_factor(w, h, angle)
        cw, ch_ = max(1, int(w * k)), max(1, int(h * k))
        x0, y0 = (w - cw) // 2, (h - ch_) // 2
        img = img[y0 : y0 + ch_, x0 : x0 + cw]
    if settings.crop is not None:
        h, w = img.shape[:2]
        crop = settings.crop
        x0, x1 = round(crop.left * w), max(round(crop.right * w), round(crop.left * w) + 1)
        y0, y1 = round(crop.top * h), max(round(crop.bottom * h), round(crop.top * h) + 1)
        img = img[y0:y1, x0:x1]
    return np.ascontiguousarray(img, dtype=np.float32)


def resize_long_edge(img: np.ndarray, max_px: int | None) -> np.ndarray:
    h, w = img.shape[:2]
    if not max_px or max(h, w) <= max_px:
        return img
    from PIL import Image

    scale = max_px / max(h, w)
    size = (max(1, round(w * scale)), max(1, round(h * scale)))
    return _per_channel(img, lambda ch: ch.resize(size, Image.Resampling.LANCZOS, reducing_gap=3.0))


def grey_world_gains(linear: np.ndarray) -> np.ndarray:
    """Auto white balance for already-rendered sources: average colour becomes neutral."""
    sample = linear[:: max(1, linear.shape[0] // 256), :: max(1, linear.shape[1] // 256)]
    means = sample.reshape(-1, 3).mean(axis=0)
    if np.any(means <= 1e-6):
        return np.ones(3, dtype=np.float32)
    return (means.mean() / means).astype(np.float32)


def _temperature_tint_gains(temperature: float, tint: float) -> np.ndarray:
    t, m = temperature / 100, tint / 100
    gains = np.array(
        [math.exp(0.35 * t), math.exp(-0.25 * m), math.exp(-0.35 * t)], dtype=np.float32
    )
    # Keep mid-grey luminance unchanged so temperature does not also change brightness.
    return gains / float(gains @ _LUMA)


def _s_curve(p: np.ndarray, amount: float) -> np.ndarray:
    return p - amount * p * (1 - p) * (1 - 2 * p)


def raw_base_curve(linear: np.ndarray) -> np.ndarray:
    """Scene-linear RAW -> sRGB-encoded 0..1: baseline lift with a highlight shoulder that
    maps the sensor clip point (1.0) exactly to white, then a gentle S-curve."""
    g = np.float32(2.0**RAW_BASELINE_EV)
    y = np.clip(linear, 0, None) * g
    y = y * (1 + y / (g * g)) / (1 + y)
    return _s_curve(np.clip(linear_to_srgb(y), 0, 1), RAW_BASE_CONTRAST)


def apply_tone(
    linear: np.ndarray, settings: DevelopSettings, *, scene_referred: bool = False
) -> np.ndarray:
    """Scene-linear -> sRGB-encoded 0..1 with the recipe's colour and tone adjustments."""
    x = linear
    if settings.temperature or settings.tint:
        x = x * _temperature_tint_gains(settings.temperature, settings.tint)
    if settings.exposure:
        x = x * np.float32(2.0**settings.exposure)
    p = raw_base_curve(x) if scene_referred else linear_to_srgb(x)

    if settings.highlights or settings.shadows:
        lum = np.maximum(p @ _LUMA, 1e-6)[..., None]
        gain = np.ones_like(lum)
        if settings.highlights:
            gain += (settings.highlights / 100) * 0.35 * _smoothstep(0.5, 1.0, lum)
        if settings.shadows:
            gain += (settings.shadows / 100) * 0.8 * (1 - _smoothstep(0.0, 0.5, lum))
        p = p * np.clip(gain, 0, None)

    p = np.clip(p, 0, 1)
    if settings.contrast:
        c = settings.contrast / 100
        p = _s_curve(p, c)
    if settings.saturation:
        lum = (p @ _LUMA)[..., None]
        p = lum + (p - lum) * (1 + settings.saturation / 100)
    return np.clip(p, 0, 1).astype(np.float32)


def develop(
    linear: np.ndarray,
    settings: DevelopSettings,
    max_px: int | None,
    *,
    scene_referred: bool = False,
) -> np.ndarray:
    img = apply_geometry(linear, settings)
    img = resize_long_edge(img, max_px)
    from fotomind.modules.imaging.finishing import finish

    return finish(apply_tone(img, settings, scene_referred=scene_referred), settings)
