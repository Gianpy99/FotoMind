"""Finishing tools (EPIC 6.12): classic, non-AI image maths on the rendered image.

Every engine renders its base image (sRGB-encoded 0..1, already cropped and resized) and then
calls ``finish``, so these tools mean the same on LibRaw and RawTherapee. Order:
noise reduction -> dehaze -> whites/blacks -> clarity/texture -> tone curve -> HSL -> vibrance
-> black & white -> colour grading -> sharpening -> vignette -> grain.

Scales: clarity, texture and dehaze follow the image size (a 2048 px preview looks like the
full-size export); sharpening, noise reduction and grain work in output pixels, like Lightroom.
Everything is deterministic (grain uses a fixed seed), so a recipe always renders the same.
"""

import math

import numpy as np

from fotomind.modules.editing.settings import (
    BANDS,
    Bands,
    ColorGrading,
    DevelopSettings,
    Hsl,
    ToneCurve,
)
from fotomind.modules.imaging.pipeline import _LUMA, _smoothstep, linear_to_srgb, srgb_to_linear

GRAIN_SEED = 6012
CURVE_LUT_SIZE = 1024
# Noise of each B3-spline "a trous" level relative to level 0, for white noise.
_ATROUS_NOISE = (1.0, 0.2250, 0.0968, 0.0461, 0.0228)
_B3 = (1 / 16, 4 / 16, 6 / 16, 4 / 16, 1 / 16)
_CENTRES = np.array(list(BANDS.values()), dtype=np.float32)


# --- Blurs and wavelets -------------------------------------------------------------------


def _box_last(a: np.ndarray, radius: int) -> np.ndarray:
    """Mean over 2*radius+1 samples along the last axis (edges repeated)."""
    if radius < 1:
        return a
    n = a.shape[-1]
    pad = [(0, 0)] * (a.ndim - 1) + [(radius + 1, radius)]
    c = np.cumsum(np.pad(a, pad, mode="edge"), axis=-1, dtype=np.float64)
    width = 2 * radius + 1
    return ((c[..., width : width + n] - c[..., :n]) / width).astype(np.float32)


def _box_sizes(sigma: float, passes: int = 3) -> list[int]:
    """Box widths whose repeated application approximates a Gaussian (Kovesi 2010)."""
    ideal = math.sqrt(12 * sigma * sigma / passes + 1)
    low = int(ideal) - (1 - int(ideal) % 2)
    high = low + 2
    m = round(
        (12 * sigma * sigma - passes * low * low - 4 * passes * low - 3 * passes) / (-4 * low - 4)
    )
    return [low if i < m else high for i in range(passes)]


def _gauss_direct(a: np.ndarray, sigma: float) -> np.ndarray:
    for width in _box_sizes(sigma):
        r = (width - 1) // 2
        a = _box_last(a, r)
        a = np.swapaxes(_box_last(np.swapaxes(a, -1, -2), r), -1, -2)
    return a


def gaussian(a: np.ndarray, sigma: float) -> np.ndarray:
    """Gaussian blur of a 2-D array; large radii are blurred on a reduced copy."""
    if sigma < 0.4:
        return a
    if sigma <= 12:
        return _gauss_direct(np.asarray(a, dtype=np.float32), sigma)
    from PIL import Image

    h, w = a.shape
    factor = sigma / 6
    small_size = (max(1, round(w / factor)), max(1, round(h / factor)))
    small = np.asarray(
        Image.fromarray(a.astype(np.float32)).resize(small_size, Image.Resampling.BOX)
    )
    small = _gauss_direct(small, sigma * small_size[0] / w)
    big = Image.fromarray(small.astype(np.float32)).resize((w, h), Image.Resampling.BILINEAR)
    return np.asarray(big, dtype=np.float32)


def _atrous_smooth(a: np.ndarray, step: int) -> np.ndarray:
    for axis in (0, 1):
        if a.shape[axis] <= 2 * step:
            continue
        pad = [(0, 0), (0, 0)]
        pad[axis] = (2 * step, 2 * step)
        p = np.pad(a, pad, mode="reflect")
        n = a.shape[axis]
        out = np.zeros_like(a)
        for k, weight in enumerate(_B3):
            sl = [slice(None), slice(None)]
            sl[axis] = slice(k * step, k * step + n)
            out += weight * p[tuple(sl)]
        a = out
    return a


def wavelet_denoise(y: np.ndarray, strength: float, levels: int = 4) -> np.ndarray:
    """Soft-threshold the fine "a trous" wavelet levels of ``y`` (noise estimated by MAD)."""
    details: list[np.ndarray] = []
    current = y
    for level in range(levels):
        smooth = _atrous_smooth(current, 2**level)
        details.append(current - smooth)
        current = smooth
    sigma0 = float(np.median(np.abs(details[0]))) / 0.6745
    out = current
    for level, detail in enumerate(details):
        t = strength * 3.0 * sigma0 * _ATROUS_NOISE[level]
        out = out + np.sign(detail) * np.maximum(np.abs(detail) - t, 0)
    return out.astype(np.float32)


# --- Colour helpers -----------------------------------------------------------------------


def _luma(p: np.ndarray) -> np.ndarray:
    return p @ _LUMA


def _with_luma(p: np.ndarray, y_old: np.ndarray, y_new: np.ndarray) -> np.ndarray:
    """Change brightness by adding the same amount to every channel (keeps colour offsets)."""
    return p + (y_new - y_old)[..., None]


def rgb_to_hsv(p: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    mx, mn = p.max(axis=-1), p.min(axis=-1)
    delta = mx - mn
    safe = np.where(delta > 1e-6, delta, 1)
    r, g, b = p[..., 0], p[..., 1], p[..., 2]
    h = np.where(
        mx == r, ((g - b) / safe) % 6, np.where(mx == g, (b - r) / safe + 2, (r - g) / safe + 4)
    )
    h = np.where(delta > 1e-6, h * 60, 0).astype(np.float32)
    s = np.where(mx > 1e-6, delta / np.maximum(mx, 1e-6), 0).astype(np.float32)
    return h, s, mx.astype(np.float32)


def hsv_to_rgb(h: np.ndarray, s: np.ndarray, v: np.ndarray) -> np.ndarray:
    h6 = (h % 360) / 60
    c = v * s
    x = c * (1 - np.abs(h6 % 2 - 1))
    m = v - c
    zero = np.zeros_like(c)
    sector = np.floor(h6).astype(np.int32) % 6
    choices = [(c, x, zero), (x, c, zero), (zero, c, x), (zero, x, c), (x, zero, c), (c, zero, x)]
    out = np.empty((*h.shape, 3), dtype=np.float32)
    for ch in range(3):
        out[..., ch] = np.choose(sector, [choice[ch] for choice in choices]) + m
    return out


def band_curve(values: list[float], hue: np.ndarray) -> np.ndarray:
    """Per-pixel value interpolated between the two nearest colour-band sliders."""
    centres = np.append(_CENTRES, 360.0)
    vals = np.append(np.asarray(values, dtype=np.float32), values[0])
    return np.interp(hue % 360, centres, vals).astype(np.float32)


def _hue_rgb(hue: float) -> np.ndarray:
    """A luminance-neutral colour direction for ``hue``."""
    rgb = hsv_to_rgb(np.array([hue], np.float32), np.ones(1, np.float32), np.ones(1, np.float32))[0]
    return (rgb - float(rgb @ _LUMA)).astype(np.float32)


# --- Tools --------------------------------------------------------------------------------


def reduce_noise(p: np.ndarray, luminance: float, colour: float) -> np.ndarray:
    y = _luma(p)
    cr, cb = p[..., 0] - y, p[..., 2] - y
    y_new = wavelet_denoise(y, luminance / 100) if luminance else y
    if colour:
        sigma = 0.5 + 3.5 * colour / 100
        cr, cb = gaussian(cr, sigma), gaussian(cb, sigma)
    r, b = y_new + cr, y_new + cb
    g = (y_new - _LUMA[0] * r - _LUMA[2] * b) / _LUMA[1]
    return np.stack([r, g, b], axis=-1)


def dehaze(p: np.ndarray, amount: float) -> np.ndarray:
    """Dark-channel-prior haze removal (+) or added haze (-), in linear light."""
    lin = srgb_to_linear(np.clip(p, 0, 1))
    dark = lin.min(axis=-1)
    flat = dark.ravel()
    top = flat >= np.quantile(flat, 0.999)
    airlight = np.maximum(lin.reshape(-1, 3)[top].mean(axis=0), 1e-3).astype(np.float32)
    if amount < 0:
        k = -amount / 100 * 0.6
        return linear_to_srgb(lin * (1 - k) + airlight * k)
    omega = amount / 100 * 0.9
    long_edge = max(p.shape[:2])
    haze = gaussian(dark, max(1.0, 0.01 * long_edge)) / float(airlight.max())
    t = np.clip(1 - omega * haze, 0.3, 1)[..., None]
    return linear_to_srgb(np.clip((lin - airlight) / t + airlight, 0, None))


def whites_blacks(p: np.ndarray, whites: float, blacks: float) -> np.ndarray:
    y = _luma(p)
    y_new = y
    if whites:
        y_new = y_new + whites / 100 * 0.15 * _smoothstep(0.6, 1.0, y)
    if blacks:
        y_new = y_new + blacks / 100 * 0.15 * (1 - _smoothstep(0.0, 0.35, y))
    return _with_luma(p, y, y_new)


def local_contrast(p: np.ndarray, clarity: float, texture: float) -> np.ndarray:
    y = _luma(p)
    long_edge = max(p.shape[:2])
    y_new = y
    if clarity:
        detail = y - gaussian(y, max(2.0, 0.012 * long_edge))
        midtones = np.clip(1 - (2 * y - 1) ** 2, 0, 1)
        y_new = y_new + clarity / 100 * 0.9 * detail * midtones
    if texture:
        detail = y - gaussian(y, max(1.5, 0.003 * long_edge))
        y_new = y_new + texture / 100 * 0.8 * detail
    return _with_luma(p, y, y_new)


def monotone_lut(points: tuple[tuple[float, float], ...]) -> np.ndarray:
    """Monotone cubic (Fritsch-Carlson) curve through ``points`` with (0,0)/(1,1) implied."""
    pts = list(points)
    if not pts or pts[0][0] > 0:
        pts.insert(0, (0.0, 0.0))
    if pts[-1][0] < 1:
        pts.append((1.0, 1.0))
    x = np.array([q[0] for q in pts], dtype=np.float64)
    y = np.array([q[1] for q in pts], dtype=np.float64)
    d = np.diff(y) / np.diff(x)
    m = np.empty_like(x)
    m[0], m[-1] = d[0], d[-1]
    m[1:-1] = np.where(d[:-1] * d[1:] > 0, (d[:-1] + d[1:]) / 2, 0)
    for i, slope in enumerate(d):
        if slope == 0:
            m[i] = m[i + 1] = 0
            continue
        a, b = m[i] / slope, m[i + 1] / slope
        s = a * a + b * b
        if s > 9:
            tau = 3 / math.sqrt(s)
            m[i], m[i + 1] = tau * a * slope, tau * b * slope
    xs = np.linspace(0, 1, CURVE_LUT_SIZE)
    idx = np.clip(np.searchsorted(x, xs, side="right") - 1, 0, len(x) - 2)
    h = x[idx + 1] - x[idx]
    t = (xs - x[idx]) / h
    h00, h10 = 2 * t**3 - 3 * t**2 + 1, t**3 - 2 * t**2 + t
    h01, h11 = -2 * t**3 + 3 * t**2, t**3 - t**2
    out = h00 * y[idx] + h10 * h * m[idx] + h01 * y[idx + 1] + h11 * h * m[idx + 1]
    return np.clip(out, 0, 1).astype(np.float32)


def _apply_lut(values: np.ndarray, lut: np.ndarray) -> np.ndarray:
    pos = np.clip(values, 0, 1) * (len(lut) - 1)
    return np.interp(pos, np.arange(len(lut)), lut).astype(np.float32)


def tone_curve(p: np.ndarray, curve: ToneCurve) -> np.ndarray:
    if curve.rgb:
        p = _apply_lut(p, monotone_lut(curve.rgb))
    for c, pts in enumerate((curve.red, curve.green, curve.blue)):
        if pts:
            p[..., c] = _apply_lut(p[..., c], monotone_lut(pts))
    return p


def hsl(p: np.ndarray, adjust: Hsl) -> np.ndarray:
    h, s, v = rgb_to_hsv(np.clip(p, 0, 1))
    if not adjust.hue.is_neutral():
        h = h + band_curve(adjust.hue.values(), h) / 100 * 30
    sat = s
    if not adjust.saturation.is_neutral():
        sat = np.clip(s * (1 + band_curve(adjust.saturation.values(), h) / 100), 0, 1)
    out = hsv_to_rgb(h, sat, v)
    if not adjust.luminance.is_neutral():
        y = _luma(out)
        gain = band_curve(adjust.luminance.values(), h) / 100 * 0.5 * np.minimum(1, 2 * s)
        out = _with_luma(out, y, y * (1 + gain))
    return out


def vibrance(p: np.ndarray, amount: float) -> np.ndarray:
    """Saturation that favours muted colours and spares skin tones."""
    h, s, _ = rgb_to_hsv(np.clip(p, 0, 1))
    k = amount / 100
    if k > 0:
        skin = 1 - 0.5 * np.clip(1 - np.abs(((h - 25 + 180) % 360) - 180) / 25, 0, 1)
        factor = 1 + k * (1 - s) ** 2 * skin
    else:
        factor = 1 + k * (0.5 + 0.5 * s)
    y = _luma(p)[..., None]
    return y + (p - y) * factor[..., None]


def black_and_white(p: np.ndarray, mix: Bands | None) -> np.ndarray:
    y = _luma(p)
    if mix is not None:
        h, s, _ = rgb_to_hsv(np.clip(p, 0, 1))
        y = y * (1 + band_curve(mix.values(), h) / 100 * 0.8 * np.minimum(1, 1.5 * s))
    return np.repeat(y[..., None], 3, axis=-1)


def color_grading(p: np.ndarray, grading: ColorGrading) -> np.ndarray:
    y = np.clip(_luma(p), 0, 1)
    pivot = 0.5 - grading.balance / 100 * 0.2
    w_shadows = 1 - _smoothstep(0.0, pivot + 0.25, y)
    w_highlights = _smoothstep(pivot - 0.25, 1.0, y)
    w_mid = np.clip(1 - w_shadows - w_highlights, 0, 1)
    out = p
    for zone, weight in (
        (grading.shadows, w_shadows),
        (grading.midtones, w_mid),
        (grading.highlights, w_highlights),
    ):
        if zone.saturation:
            offset = _hue_rgb(zone.hue) * (zone.saturation / 100 * 0.3)
            out = out + weight[..., None] * offset
    return out


def sharpen(p: np.ndarray, amount: float, radius: float, masking: float) -> np.ndarray:
    y = _luma(p)
    detail = y - gaussian(y, radius)
    gain = amount / 100 * 1.5
    if masking:
        edges = gaussian(np.abs(y - gaussian(y, 1.5)), 1.0)
        threshold = masking / 100 * 0.04
        detail = detail * _smoothstep(0.25 * threshold, threshold, edges)
    return _with_luma(p, y, y + gain * detail)


def vignette(p: np.ndarray, amount: float, midpoint: float) -> np.ndarray:
    h, w = p.shape[:2]
    yy = (np.arange(h, dtype=np.float32) - (h - 1) / 2) / max(1, (h - 1) / 2)
    xx = (np.arange(w, dtype=np.float32) - (w - 1) / 2) / max(1, (w - 1) / 2)
    r = np.sqrt(xx[None, :] ** 2 + yy[:, None] ** 2) / math.sqrt(2)
    start = 0.1 + 0.6 * midpoint / 100
    falloff = _smoothstep(start, 1.0, r)[..., None] * 0.8
    k = amount / 100
    if k < 0:
        return p * (1 + k * falloff)
    return p + (1 - p) * k * falloff


def grain(p: np.ndarray, amount: float, size: float) -> np.ndarray:
    h, w = p.shape[:2]
    rng = np.random.default_rng(GRAIN_SEED)
    noise = rng.standard_normal((h, w), dtype=np.float32)
    noise = gaussian(noise, 0.3 + size / 100 * 1.7)
    noise /= max(float(noise.std()), 1e-6)
    y = np.clip(_luma(p), 0, 1)
    strength = amount / 100 * 0.08 * (0.4 + 2.4 * y * (1 - y))
    return p + (noise * strength)[..., None]


def finish(p: np.ndarray, s: DevelopSettings) -> np.ndarray:
    """Apply the recipe's finishing tools to sRGB-encoded 0..1 pixels (returns a new array)."""
    if not s.has_finishing():
        return p
    p = np.asarray(p, dtype=np.float32).copy()
    if s.noise_reduction or s.color_noise_reduction:
        p = reduce_noise(p, s.noise_reduction, s.color_noise_reduction)
    if s.dehaze:
        p = dehaze(p, s.dehaze)
    if s.whites or s.blacks:
        p = whites_blacks(p, s.whites, s.blacks)
    if s.clarity or s.texture:
        p = local_contrast(p, s.clarity, s.texture)
    p = np.clip(p, 0, 1)
    if s.tone_curve is not None:
        p = tone_curve(p, s.tone_curve)
    if s.hsl is not None:
        p = hsl(p, s.hsl)
    if s.vibrance:
        p = vibrance(p, s.vibrance)
    if s.monochrome:
        p = black_and_white(np.clip(p, 0, 1), s.bw_mix)
    if s.color_grading is not None:
        p = color_grading(p, s.color_grading)
    if s.sharpen_amount:
        p = sharpen(p, s.sharpen_amount, s.sharpen_radius, s.sharpen_masking)
    if s.vignette:
        p = vignette(np.clip(p, 0, 1), s.vignette, s.vignette_midpoint)
    if s.grain:
        p = grain(p, s.grain, s.grain_size)
    return np.clip(p, 0, 1).astype(np.float32)
