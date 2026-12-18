"""Spike adapter (EPIC 6.3): develop with ``rawtherapee-cli`` and a generated ``.pp3`` profile.

RawTherapee handles demosaic, white-balance mode, exposure/tone/colour, coarse and fine
rotation and lens-profile correction (Lensfun). Two steps stay in FotoMind so recipes keep
one meaning across engines: relative temperature/tint (RawTherapee only knows absolute
Kelvin) and the fractional crop (applied after RawTherapee's auto-filled rotation).
Verified with RawTherapee 5.13 on real ARW/CR2 files (ADR-0004): rotation sign, version
detection and Lensfun auto-detection. Without ``-d`` the base is RawTherapee's neutral profile,
so output does not depend on the PC's RawTherapee preferences; RAW sources get a fixed base look
(``RAW_BASE_*``) tuned so the default recipe matches the LibRaw engine on the Sony ARW and Canon
CR2 reference files (10th/50th/90th percentiles within ~0.03).
"""

import math
import os
import re
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

import numpy as np

from fotomind.modules.editing.settings import DevelopSettings
from fotomind.modules.imaging.engine import (
    EngineUnavailableError,
    Rendered,
    RenderRequest,
    UnsupportedSourceError,
)
from fotomind.modules.imaging.finishing import finish
from fotomind.modules.imaging.libraw import IMAGE_SUFFIXES, RAW_SUFFIXES, _detail_needed, _to_float
from fotomind.modules.imaging.pipeline import (
    _temperature_tint_gains,
    linear_to_srgb,
    resize_long_edge,
    srgb_to_linear,
)

PP3_VERSION = 349
RAW_BASE_EV = 0.9
RAW_BASE_HIGHLIGHT_COMPRESSION = 50
RAW_BASE_CONTRAST = 5
TIMEOUT_S = 300
_VERSION_RE = re.compile(r"version\s+([0-9][\w.\-]*)", re.IGNORECASE)


def find_cli(configured: str | None = None) -> Path | None:
    """Locate ``rawtherapee-cli``: explicit setting, then PATH, then default install dirs."""
    candidates: list[str | None] = [
        configured,
        os.environ.get("FOTOMIND_RAWTHERAPEE_CLI"),
        shutil.which("rawtherapee-cli"),
    ]
    for base in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)")):
        if base:
            root = Path(base) / "RawTherapee"
            found = sorted(root.glob("*/rawtherapee-cli.exe"), reverse=True)
            found += [root / "rawtherapee-cli.exe"]
            candidates += [str(p) for p in found]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    return None


def build_pp3(
    settings: DevelopSettings, resize_px: int | None, *, raw: bool = True
) -> tuple[str, list[str]]:
    """Partial processing profile for ``settings``; returns (pp3 text, warnings).

    ``raw`` adds the base look so RAW renders match the LibRaw engine; non-RAW sources stay neutral.
    """
    warnings: list[str] = []
    base_ev, base_hc, base_contrast = (
        (RAW_BASE_EV, RAW_BASE_HIGHLIGHT_COMPRESSION, RAW_BASE_CONTRAST) if raw else (0.0, 0, 0)
    )
    wb = "Camera" if settings.white_balance == "as_shot" else "autold"
    highlights = max(0.0, -settings.highlights)
    shadows = max(0.0, settings.shadows)
    if settings.highlights > 0:
        warnings.append("RawTherapee spike: positive Highlights is not mapped.")
    if settings.shadows < 0:
        warnings.append("RawTherapee spike: negative Shadows is not mapped.")
    sections: dict[str, dict[str, object]] = {
        "Version": {"AppVersion": "5.10", "Version": PP3_VERSION},
        "Exposure": {
            "Auto": "false",
            "Compensation": round(settings.exposure + base_ev, 4),
            "Brightness": 0,
            "Contrast": max(-100, min(100, round(settings.contrast) + base_contrast)),
            "Saturation": round(settings.saturation),
            "HighlightCompr": base_hc,
        },
        "Shadows & Highlights": {
            "Enabled": str(bool(highlights or shadows)).lower(),
            "Highlights": round(highlights),
            "Shadows": round(shadows),
        },
        "White Balance": {"Enabled": "true", "Setting": wb},
        "Coarse Transformation": {
            "Rotate": settings.rotate,
            "HorizontalFlip": str(settings.flip_horizontal).lower(),
            "VerticalFlip": "false",
        },
        # RawTherapee's fine rotation is counter-clockwise positive (verified on real RAWs).
        "Rotation": {"Degree": round(-settings.straighten, 3)},
        "Common Properties for Transformations": {"Method": "log", "AutoFill": "true"},
        "LensProfile": {
            "LcMode": "lfauto" if settings.lens_correction else "none",
            "UseDistortion": str(settings.lens_correction).lower(),
            "UseVignette": str(settings.lens_correction).lower(),
            "UseCA": "false",
        },
        "Crop": {"Enabled": "false"},
        "Color Management": {"OutputProfile": "RT_sRGB"},
    }
    if resize_px:
        sections["Resize"] = {
            "Enabled": "true",
            "AppliesTo": "Full image",
            "Method": "Lanczos",
            "DataSpecified": 3,
            "Width": resize_px,
            "Height": resize_px,
            "AllowUpscaling": "false",
        }
    lines: list[str] = []
    for name, values in sections.items():
        lines.append(f"[{name}]")
        lines += [f"{key}={value}" for key, value in values.items()]
        lines.append("")
    return "\n".join(lines), warnings


def _crop(img: np.ndarray, settings: DevelopSettings) -> np.ndarray:
    if settings.crop is None:
        return img
    h, w = img.shape[:2]
    c = settings.crop
    x0, y0 = round(c.left * w), round(c.top * h)
    x1, y1 = max(round(c.right * w), x0 + 1), max(round(c.bottom * h), y0 + 1)
    return np.ascontiguousarray(img[y0:y1, x0:x1])


def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, timeout=TIMEOUT_S, check=False)


@lru_cache(maxsize=4)
def _cli_version(cli: str) -> str:
    try:
        result = _run([cli, "-h"])
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    match = _VERSION_RE.search(f"{result.stdout}\n{result.stderr}")
    return match.group(1) if match else "unknown"


class RawTherapeeEngine:
    engine_id = "rawtherapee"

    def __init__(self, cli: str | Path | None = None) -> None:
        self._configured = str(cli) if cli else None

    def cli(self) -> Path:
        found = find_cli(self._configured)
        if found is None:
            raise EngineUnavailableError(
                "rawtherapee-cli not found; install RawTherapee or set FOTOMIND_RAWTHERAPEE_CLI"
            )
        return found

    def version(self) -> str:
        return f"RawTherapee {_cli_version(str(self.cli()))}"

    def render(self, request: RenderRequest) -> Rendered:
        import tifffile

        settings = request.settings
        suffix = request.source.suffix.lower()
        if suffix not in RAW_SUFFIXES and suffix not in IMAGE_SUFFIXES:
            raise UnsupportedSourceError(
                f"RawTherapee adapter cannot develop {request.source.name}"
            )
        cli = self.cli()
        resize_px = math.ceil(_detail_needed(settings, request.max_px)) if request.max_px else None
        profile, warnings = build_pp3(settings, resize_px, raw=suffix in RAW_SUFFIXES)
        with tempfile.TemporaryDirectory(prefix="fotomind-rt-") as tmp:
            pp3 = Path(tmp) / "recipe.pp3"
            out = Path(tmp) / "out.tif"
            pp3.write_text(profile, encoding="utf-8")
            command = [str(cli), "-o", str(out), "-p", str(pp3), "-t", "-b16", "-Y", "-c"]
            result = _run([*command, str(request.source)])
            if result.returncode != 0 or not out.is_file():
                detail = (result.stderr or result.stdout or "").strip()[-400:]
                raise RuntimeError(f"rawtherapee-cli failed ({result.returncode}): {detail}")
            pixels = _to_float(tifffile.imread(out))
        if settings.temperature or settings.tint:
            linear = srgb_to_linear(pixels) * _temperature_tint_gains(
                settings.temperature, settings.tint
            )
            pixels = np.clip(linear_to_srgb(linear), 0, 1)
        pixels = resize_long_edge(_crop(pixels, settings), request.max_px)
        pixels = finish(pixels, settings)
        return Rendered(
            pixels=pixels.astype(np.float32),
            engine_id=self.engine_id,
            engine_version=self.version(),
            warnings=warnings,
        )
