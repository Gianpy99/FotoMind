import io
import subprocess
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from fotomind.modules.editing.settings import (
    ORIGINAL,
    Crop,
    DevelopSettings,
    describe_change,
    parse_settings,
    render_key,
)
from fotomind.modules.imaging import rawtherapee
from fotomind.modules.imaging.engine import EngineUnavailableError, RenderRequest
from fotomind.modules.imaging.libraw import LibRawEngine
from fotomind.modules.imaging.pipeline import apply_tone, develop, raw_base_curve

Image = pytest.importorskip("PIL.Image")
tifffile = pytest.importorskip("tifffile")


@pytest.fixture
def noise_png(tmp_path: Path) -> tuple[Path, np.ndarray]:
    pixels = (np.random.default_rng(1).random((60, 80, 3)) * 255).astype(np.uint8)
    path = tmp_path / "noise.png"
    Image.fromarray(pixels).save(path)
    return path, pixels


def _grey(value: float, shape: tuple[int, int] = (8, 8)) -> np.ndarray:
    return np.full((*shape, 3), value, dtype=np.float32)


def test_settings_validation_and_normalisation() -> None:
    with pytest.raises(ValidationError):
        DevelopSettings(exposure=6)
    with pytest.raises(ValidationError):
        DevelopSettings.model_validate({"sparkle": 10})  # unknown fields are rejected
    with pytest.raises(ValidationError):
        Crop(left=0.5, right=0.505)
    assert DevelopSettings(crop=Crop()).crop is None  # a full-frame crop is no crop
    assert parse_settings(None) == ORIGINAL
    with pytest.raises(ValueError, match="version"):
        parse_settings({"version": 99})


def test_render_key_depends_on_settings_and_engine_only() -> None:
    a = DevelopSettings(exposure=0.5)
    assert render_key(a, "libraw") == render_key(DevelopSettings(exposure=0.50000001), "libraw")
    assert render_key(a, "libraw") != render_key(a, "rawtherapee")
    assert render_key(a, "libraw") != render_key(ORIGINAL, "libraw")


def test_describe_change_labels() -> None:
    assert describe_change(ORIGINAL, DevelopSettings(exposure=0.5)) == "Exposure +0.50 EV"
    assert describe_change(ORIGINAL, DevelopSettings(rotate=90)) == "Rotate 90°"
    both = DevelopSettings(contrast=10, shadows=20)
    assert describe_change(ORIGINAL, both) == "Contrast, Shadows"
    assert describe_change(both, ORIGINAL) == "Reset to original"


def test_original_settings_round_trip_8_bit_source(noise_png) -> None:
    path, pixels = noise_png
    rendered = LibRawEngine().render(RenderRequest(path, ORIGINAL))
    out = (rendered.pixels * 255 + 0.5).astype(np.uint8)
    assert np.array_equal(out, pixels)
    assert rendered.engine_id == "libraw"
    assert "fotomind-pipeline" in rendered.engine_version


def test_geometry_rotate_flip_straighten_crop() -> None:
    img = np.zeros((40, 100, 3), dtype=np.float32)
    img[:, :10] = 1.0  # bright left edge
    rotated = develop(img, DevelopSettings(rotate=90), None)
    assert rotated.shape[:2] == (100, 40)
    assert rotated[:10].mean() > 0.9  # clockwise: the left edge becomes the top
    flipped = develop(img, DevelopSettings(flip_horizontal=True), None)
    assert flipped[:, -10:].mean() > 0.9
    straight = develop(img, DevelopSettings(straighten=10), None)
    assert straight.shape[0] < 40 and straight.shape[1] < 100
    assert straight.shape[1] / straight.shape[0] == pytest.approx(2.5, rel=0.05)
    cropped = develop(img, DevelopSettings(crop=Crop(left=0.5, top=0.25, bottom=0.75)), 25)
    assert cropped.shape[:2] == (10, 25)  # 50x20 crop, long edge resized to 25


def test_tone_adjustments_move_in_the_right_direction() -> None:
    mid = _grey(0.18)
    base = apply_tone(mid, ORIGINAL)[0, 0]
    assert apply_tone(mid, DevelopSettings(exposure=1))[0, 0, 0] > base[0]
    assert apply_tone(mid, DevelopSettings(shadows=80))[0, 0, 0] > base[0]
    warm = apply_tone(mid, DevelopSettings(temperature=50))[0, 0]
    assert warm[0] > warm[2]
    bright = _grey(0.8)
    assert (
        apply_tone(bright, DevelopSettings(highlights=-80))[0, 0, 0]
        < apply_tone(bright, ORIGINAL)[0, 0, 0]
    )
    colour = np.array([[[0.4, 0.2, 0.1]]], dtype=np.float32)
    flat = apply_tone(colour, DevelopSettings(saturation=-100))[0, 0]
    assert flat.max() - flat.min() < 1e-3


def test_raw_base_curve_lifts_midtones_and_maps_sensor_clip_to_white() -> None:
    ramp = np.linspace(0, 1, 256, dtype=np.float32)[None, :, None].repeat(3, axis=-1)
    out = raw_base_curve(ramp)[0, :, 0]
    assert out[0] == pytest.approx(0, abs=1e-6)
    assert out[-1] == pytest.approx(1, abs=1e-5)
    assert np.all(np.diff(out) >= 0)
    mid = _grey(0.18)
    assert (
        apply_tone(mid, ORIGINAL, scene_referred=True)[0, 0, 0] > apply_tone(mid, ORIGINAL)[0, 0, 0]
    )


def _tagged_jpeg(
    path: Path, make: str, model: str, lens: str, focal: float, f_number: float
) -> Path:
    """300x200 vertical grey stripes (10 px) with camera/lens EXIF."""
    from PIL.TiffImagePlugin import IFDRational

    row = np.where((np.arange(300) // 10) % 2, 200, 60).astype(np.uint8)
    im = Image.fromarray(np.broadcast_to(row[None, :, None], (200, 300, 3)).copy())
    exif = Image.Exif()
    exif[271], exif[272] = make, model
    sub = exif.get_ifd(0x8769)
    sub[42036], sub[37386], sub[33437] = lens, IFDRational(focal), IFDRational(f_number)
    im.save(path, quality=95, exif=exif)
    return path


def test_lens_profiles_correct_distortion_and_vignetting(tmp_path: Path) -> None:
    pytest.importorskip("lensfunpy")
    engine = LibRawEngine()

    def both(path: Path):  # type: ignore[no-untyped-def]
        off = engine.render(RenderRequest(path, DevelopSettings()))
        on = engine.render(RenderRequest(path, DevelopSettings(lens_correction=True)))
        assert on.pixels.shape == off.pixels.shape and "Lensfun" in on.engine_version
        return off.pixels, on

    # Sony FE 24-70 at 24 mm: strong barrel distortion, auto-scaled with no empty borders.
    sony = _tagged_jpeg(tmp_path / "s.jpg", "SONY", "ILCE-7M2", "FE 24-70mm F4 ZA OSS", 24, 4)
    off, on = both(sony)
    assert on.warnings == ["Lensfun has no vignetting data for Sony FE 24-70mm f/4 ZA OSS."]
    assert np.abs(on.pixels - off).max() > 0.2  # stripes near the edges moved
    assert on.pixels.min() >= off.min() - 0.02  # no black corners

    # Canon EF 50 STM wide open: vignetting only, the corners of the frame get brighter.
    canon = _tagged_jpeg(tmp_path / "c.jpg", "Canon", "Canon EOS 100D", "EF50mm f/1.8 STM", 50, 1.8)
    off, on = both(canon)
    assert "no distortion/colour fringing data" in on.warnings[0]
    assert on.pixels[:10, :10].mean() > off[:10, :10].mean() + 0.02
    assert on.pixels[95:105, 145:155].mean() == pytest.approx(off[95:105, 145:155].mean(), abs=0.01)


def test_lens_correction_warns_when_no_profile_applies(tmp_path: Path, noise_png) -> None:
    pytest.importorskip("lensfunpy")
    engine = LibRawEngine()
    no_exif = engine.render(RenderRequest(noise_png[0], DevelopSettings(lens_correction=True)))
    assert "No lens information" in no_exif.warnings[0]
    unknown = _tagged_jpeg(tmp_path / "odd.jpg", "SONY", "ILCE-7M2", "Mystery 13mm F0.9", 24, 4)
    rendered = engine.render(RenderRequest(unknown, DevelopSettings(lens_correction=True)))
    assert "No Lensfun profile for SONY ILCE-7M2 + Mystery 13mm F0.9" in rendered.warnings[0]


def test_encoders_embed_srgb_profile() -> None:
    from fotomind.modules.imaging.encode import encode

    pixels = np.random.default_rng(0).random((20, 30, 3)).astype(np.float32)
    jpeg = encode(pixels, "jpeg", quality=90)
    with Image.open(io.BytesIO(jpeg.data)) as im:
        assert im.size == (30, 20) and im.info.get("icc_profile")
    tiff = encode(pixels, "tiff", bit_depth=16)
    with tifffile.TiffFile(io.BytesIO(tiff.data)) as tf:
        page = tf.pages[0]
        assert page.dtype == np.uint16 and page.shape == (20, 30, 3)
        assert 34675 in page.tags  # ICC profile
    assert (tiff.extension, jpeg.extension) == (".tif", ".jpg")


def test_pp3_maps_recipe_to_rawtherapee_sections() -> None:
    settings = DevelopSettings(
        exposure=1.5,
        white_balance="auto",
        contrast=20,
        highlights=-40,
        shadows=30,
        rotate=90,
        straighten=2,
        lens_correction=True,
    )
    pp3, warnings = rawtherapee.build_pp3(settings, resize_px=2000)
    assert warnings == []
    for line in (
        "[Exposure]",
        "Compensation=2.4",
        "Contrast=25",
        "HighlightCompr=50",
        "Setting=autold",
        "Highlights=40",
        "Shadows=30",
        "Rotate=90",
        "Degree=-2.0",
        "LcMode=lfauto",
        "Width=2000",
        "OutputProfile=RT_sRGB",
    ):
        assert line in pp3.splitlines()
    neutral, _ = rawtherapee.build_pp3(settings, None, raw=False)
    assert {"Compensation=1.5", "Contrast=20", "HighlightCompr=0"} <= set(neutral.splitlines())
    _, warnings = rawtherapee.build_pp3(DevelopSettings(highlights=10, shadows=-10), None)
    assert len(warnings) == 2


def test_rawtherapee_engine_runs_cli_and_applies_crop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli = tmp_path / "rawtherapee-cli.exe"
    cli.write_bytes(b"")
    source = tmp_path / "IMG_0001.CR2"
    source.write_bytes(b"raw")
    calls: list[list[str]] = []

    def fake_run(command: list[str]) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        if command[1] == "-h":
            return subprocess.CompletedProcess(command, 0, "RawTherapee, version 5.10\n", "")
        out = Path(command[command.index("-o") + 1])
        assert "[Exposure]" in Path(command[command.index("-p") + 1]).read_text()
        tifffile.imwrite(out, np.full((100, 200, 3), 30000, dtype=np.uint16))
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(rawtherapee, "_run", fake_run)
    rawtherapee._cli_version.cache_clear()
    engine = rawtherapee.RawTherapeeEngine(cli)
    settings = DevelopSettings(crop=Crop(right=0.5))
    rendered = engine.render(RenderRequest(source, settings, max_px=None))
    assert rendered.pixels.shape == (100, 100, 3)
    assert rendered.engine_version == "RawTherapee 5.10"
    assert calls[0][-1] == str(source) and "-b16" in calls[0]


def test_rawtherapee_engine_unavailable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rawtherapee, "find_cli", lambda _configured=None: None)
    with pytest.raises(EngineUnavailableError):
        rawtherapee.RawTherapeeEngine().render(RenderRequest(tmp_path / "a.CR2", ORIGINAL))
