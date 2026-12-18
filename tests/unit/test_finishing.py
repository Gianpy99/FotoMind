import numpy as np
import pytest
from pydantic import ValidationError

from fotomind.modules.editing.settings import (
    ORIGINAL,
    DevelopSettings,
    ToneCurve,
    describe_change,
    render_key,
)
from fotomind.modules.imaging import finishing
from fotomind.modules.imaging.auto import auto_settings, noise_reduction_for_iso
from fotomind.modules.imaging.finishing import finish, monotone_lut
from fotomind.modules.imaging.pipeline import _LUMA

pytest.importorskip("PIL.Image")

PRE_FINISHING_KEYS = {
    "version",
    "exposure",
    "white_balance",
    "temperature",
    "tint",
    "contrast",
    "highlights",
    "shadows",
    "saturation",
    "rotate",
    "flip_horizontal",
    "straighten",
    "crop",
    "lens_correction",
}


def _photo(shape: tuple[int, int] = (96, 128)) -> np.ndarray:
    h, w = shape
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    img = np.stack([x / w, y / h, 0.5 + 0.3 * np.sin(x / 7)], axis=-1)
    return np.clip(img * 0.8 + 0.1, 0, 1).astype(np.float32)


def test_recipes_without_finishing_keep_their_render_keys() -> None:
    old = DevelopSettings(exposure=0.5, contrast=10)
    assert set(old.canonical()) == PRE_FINISHING_KEYS
    assert render_key(old, "libraw") != render_key(
        old.model_copy(update={"clarity": 10.0}), "libraw"
    )
    # Neutral sub-settings are the same as none at all.
    neutral = DevelopSettings(hsl={"hue": {"red": 0}}, tone_curve={"rgb": [(0, 0), (1, 1)]})
    assert neutral.hsl is None and neutral.tone_curve is None
    assert render_key(neutral, "libraw") == render_key(ORIGINAL, "libraw")


def test_defaults_are_a_no_op_and_finishing_is_deterministic() -> None:
    p = _photo()
    assert finish(p, ORIGINAL) is p
    s = DevelopSettings(grain=40, clarity=30, sharpen_amount=50, vignette=-40)
    np.testing.assert_array_equal(finish(p, s), finish(p, s))


def test_curve_validation_and_monotone_lut() -> None:
    with pytest.raises(ValidationError):
        ToneCurve(rgb=[(0.5, 0.5), (0.505, 0.6)])
    with pytest.raises(ValidationError):
        ToneCurve(rgb=[(i / 20, i / 20) for i in range(20)])
    lut = monotone_lut(((0.25, 0.1), (0.5, 0.5), (0.75, 0.95)))
    assert np.all(np.diff(lut) >= -1e-6)
    assert lut[0] == pytest.approx(0) and lut[-1] == pytest.approx(1)


def test_black_and_white_is_neutral_and_mix_lightens_a_colour() -> None:
    p = _photo()
    grey = finish(p, DevelopSettings(monochrome=True))
    assert np.allclose(grey[..., 0], grey[..., 1]) and np.allclose(grey[..., 1], grey[..., 2])
    red = np.zeros((8, 8, 3), np.float32) + np.array([0.8, 0.1, 0.1], np.float32)
    plain = finish(red, DevelopSettings(monochrome=True))
    lifted = finish(red, DevelopSettings(monochrome=True, bw_mix={"red": 60}))
    assert lifted.mean() > plain.mean() + 0.02


def test_sharpening_raises_edge_contrast_and_noise_reduction_lowers_noise() -> None:
    edge = np.zeros((32, 32, 3), np.float32) + 0.3
    edge[:, 16:] = 0.7
    sharp = finish(edge, DevelopSettings(sharpen_amount=80))
    assert sharp[:, 15].mean() < 0.3 and sharp[:, 16].mean() > 0.7

    rng = np.random.default_rng(3)
    noisy = np.clip(0.5 + rng.normal(0, 0.05, (64, 64, 3)), 0, 1).astype(np.float32)
    clean = finish(noisy, DevelopSettings(noise_reduction=80, color_noise_reduction=80))
    assert (clean @ _LUMA).std() < 0.6 * (noisy @ _LUMA).std()
    chroma = lambda a: (a[..., 0] - a[..., 2]).std()  # noqa: E731
    assert chroma(clean) < 0.6 * chroma(noisy)


def test_vignette_clarity_dehaze_hsl_and_grading_move_the_right_way() -> None:
    flat = np.full((40, 60, 3), 0.6, np.float32)
    dark = finish(flat, DevelopSettings(vignette=-60))
    assert dark[0, 0].mean() < 0.5 and dark[20, 30].mean() == pytest.approx(0.6, abs=0.01)

    p = _photo()
    assert finish(p, DevelopSettings(clarity=80)).std() > p.std()
    hazy = p * 0.5 + 0.4
    assert finish(hazy, DevelopSettings(dehaze=80)).std() > hazy.std()

    blue = np.zeros((4, 4, 3), np.float32) + np.array([0.2, 0.3, 0.7], np.float32)

    def chroma(a: np.ndarray) -> float:
        return float((a.max(axis=-1) - a.min(axis=-1)).mean())

    assert chroma(finish(blue, DevelopSettings(hsl={"saturation": {"blue": -100}}))) < 0.05
    muted = np.zeros((4, 4, 3), np.float32) + np.array([0.45, 0.5, 0.55], np.float32)
    assert chroma(finish(muted, DevelopSettings(vibrance=60))) > chroma(muted)

    grey = np.full((4, 4, 3), 0.15, np.float32)
    toned = finish(grey, DevelopSettings(color_grading={"shadows": {"hue": 225, "saturation": 60}}))
    assert toned[0, 0, 2] > toned[0, 0, 0] + 0.03


def test_grain_is_stable_and_described_in_history() -> None:
    p = _photo()
    a = finishing.grain(p, 50, 25)
    assert not np.allclose(a, p)
    np.testing.assert_array_equal(a, finishing.grain(p, 50, 25))
    assert describe_change(ORIGINAL, DevelopSettings(grain=30)) == "Grain 30"
    assert describe_change(ORIGINAL, DevelopSettings(monochrome=True)) == "Black & white on"


def test_auto_uses_vibrance_and_iso_noise_reduction_for_raw() -> None:
    scene = (_photo() ** 2.2 * 0.5).astype(np.float32)
    raw = auto_settings(scene, raw=True, iso=3200)
    assert raw.saturation == 0 and raw.noise_reduction == 20 and raw.sharpen_amount > 0
    jpeg = auto_settings(scene, raw=False)
    assert jpeg.sharpen_amount == 0 and jpeg.noise_reduction == 0
    assert noise_reduction_for_iso(None) == 0 and noise_reduction_for_iso(400) == 0
