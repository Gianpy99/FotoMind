"""Engine-agnostic, versioned development settings (DEV-001/004, ADR-0004).

A recipe describes intent (exposure, white balance, tone, colour, geometry), never pixels, so
any engine adapter can render it. Sliders are relative (-100..100, 0 = unchanged) because
engines disagree on absolute scales. When the meaning of a stored field changes, bump
``SCHEMA_VERSION`` and teach ``parse_settings`` to upgrade older recipes.
"""

import hashlib
import itertools
import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION = 1

Slider = Annotated[float, Field(ge=-100, le=100)]
Amount = Annotated[float, Field(ge=0, le=100)]
Fraction = Annotated[float, Field(ge=0, le=1)]
MIN_CROP = 0.02
MAX_CURVE_POINTS = 16
# Colour bands of the HSL and black & white mixers (hue centres in degrees, Lightroom-like).
BANDS: dict[str, float] = {
    "red": 0.0,
    "orange": 30.0,
    "yellow": 60.0,
    "green": 120.0,
    "aqua": 180.0,
    "blue": 225.0,
    "purple": 270.0,
    "magenta": 315.0,
}


class _Part(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    def is_neutral(self) -> bool:
        return self == type(self)()


class Bands(_Part):
    """One -100..100 slider per colour band."""

    red: Slider = 0.0
    orange: Slider = 0.0
    yellow: Slider = 0.0
    green: Slider = 0.0
    aqua: Slider = 0.0
    blue: Slider = 0.0
    purple: Slider = 0.0
    magenta: Slider = 0.0

    def values(self) -> list[float]:
        return [getattr(self, name) for name in BANDS]


class Hsl(_Part):
    """Per-band hue shift (+100 = towards the next band), saturation and luminance."""

    hue: Bands = Bands()
    saturation: Bands = Bands()
    luminance: Bands = Bands()


CurvePoint = tuple[Fraction, Fraction]


class ToneCurve(_Part):
    """Point curves (input, output) on the master RGB and per channel; empty = straight."""

    rgb: tuple[CurvePoint, ...] = ()
    red: tuple[CurvePoint, ...] = ()
    green: tuple[CurvePoint, ...] = ()
    blue: tuple[CurvePoint, ...] = ()

    @field_validator("rgb", "red", "green", "blue")
    @classmethod
    def _points(cls, value: tuple[CurvePoint, ...]) -> tuple[CurvePoint, ...]:
        points = tuple(sorted(value))
        if len(points) > MAX_CURVE_POINTS:
            raise ValueError(f"a curve has at most {MAX_CURVE_POINTS} points")
        if any(b[0] - a[0] < 0.01 for a, b in itertools.pairwise(points)):
            raise ValueError("curve points must be at least 0.01 apart")
        # Just the end points of a straight line is the same as no curve.
        return () if points in ((), ((0.0, 0.0), (1.0, 1.0))) else points


class GradeZone(_Part):
    hue: float = Field(default=0.0, ge=0, le=360)
    saturation: Amount = 0.0


class ColorGrading(_Part):
    """Split toning: a tint for shadows, midtones and highlights."""

    shadows: GradeZone = GradeZone()
    midtones: GradeZone = GradeZone()
    highlights: GradeZone = GradeZone()
    # Moves the shadow/highlight split: + favours the highlight tint.
    balance: Slider = 0.0


class Crop(BaseModel):
    """Fractions of the rotated and straightened image, from (left, top) to (right, bottom)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    left: Fraction = 0.0
    top: Fraction = 0.0
    right: Fraction = 1.0
    bottom: Fraction = 1.0

    @model_validator(mode="after")
    def _ordered(self) -> "Crop":
        if self.right - self.left < MIN_CROP or self.bottom - self.top < MIN_CROP:
            raise ValueError("crop must keep at least 2% of the width and height")
        return self

    def is_full(self) -> bool:
        return (self.left, self.top, self.right, self.bottom) == (0, 0, 1, 1)


class DevelopSettings(BaseModel):
    """One development recipe. The default instance is "the original, untouched"."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal[1] = SCHEMA_VERSION
    # Exposure compensation in EV stops.
    exposure: float = Field(default=0.0, ge=-5, le=5)
    # "as_shot" uses the camera's white balance, "auto" estimates a neutral grey.
    white_balance: Literal["as_shot", "auto"] = "as_shot"
    # Relative shifts on top of the white balance: warmer (+) / cooler (-), magenta (+) / green (-).
    temperature: Slider = 0.0
    tint: Slider = 0.0
    contrast: Slider = 0.0
    # Negative highlights recover bright areas; positive shadows lift dark areas.
    highlights: Slider = 0.0
    shadows: Slider = 0.0
    saturation: Slider = 0.0
    # Clockwise quarter turns, applied before the horizontal flip.
    rotate: Literal[0, 90, 180, 270] = 0
    flip_horizontal: bool = False
    # Fine rotation in degrees, clockwise positive; the image is cropped to stay rectangular.
    straighten: float = Field(default=0.0, ge=-45, le=45)
    crop: Crop | None = None
    # Lens-profile correction (distortion/vignetting) where the engine supports it.
    lens_correction: bool = False

    # Finishing tools (EPIC 6.12), applied on the rendered image by every engine.
    whites: Slider = 0.0
    blacks: Slider = 0.0
    vibrance: Slider = 0.0
    # Local contrast: clarity (mid-tones, large scale), texture (fine detail), dehaze.
    clarity: Slider = 0.0
    texture: Slider = 0.0
    dehaze: Slider = 0.0
    # Wavelet sharpening; radius in output pixels, masking protects smooth areas.
    sharpen_amount: Amount = 0.0
    sharpen_radius: float = Field(default=1.0, ge=0.5, le=3.0)
    sharpen_masking: Amount = 0.0
    # Wavelet luminance and colour noise reduction.
    noise_reduction: Amount = 0.0
    color_noise_reduction: Amount = 0.0
    hsl: Hsl | None = None
    tone_curve: ToneCurve | None = None
    # Black & white with a per-band mix (+ lightens that colour in grey).
    monochrome: bool = False
    bw_mix: Bands | None = None
    color_grading: ColorGrading | None = None
    # Post-crop vignette (- darkens the corners) and film grain.
    vignette: Slider = 0.0
    vignette_midpoint: Amount = 50.0
    grain: Amount = 0.0
    grain_size: Amount = 25.0

    @field_validator("crop")
    @classmethod
    def _full_crop_is_none(cls, value: Crop | None) -> Crop | None:
        return None if value is not None and value.is_full() else value

    @field_validator("hsl", "tone_curve", "bw_mix", "color_grading")
    @classmethod
    def _neutral_is_none(cls, value: _Part | None) -> _Part | None:
        return None if value is not None and value.is_neutral() else value

    def has_finishing(self) -> bool:
        return any(getattr(self, f) != _DEFAULTS[f] for f in FINISHING_FIELDS)

    def is_original(self) -> bool:
        return self == ORIGINAL

    def canonical(self) -> dict[str, Any]:
        """Stable JSON form: rounded floats so equal-looking recipes hash identically.

        Finishing fields at their defaults are left out, so recipes saved before they existed
        keep their render keys (and previews)."""
        data = self.model_dump(mode="json")
        for field in FINISHING_FIELDS:
            if getattr(self, field) == _DEFAULTS[field]:
                del data[field]
        return _round_floats(data)


FINISHING_FIELDS: tuple[str, ...] = (
    "whites",
    "blacks",
    "vibrance",
    "clarity",
    "texture",
    "dehaze",
    "sharpen_amount",
    "sharpen_radius",
    "sharpen_masking",
    "noise_reduction",
    "color_noise_reduction",
    "hsl",
    "tone_curve",
    "monochrome",
    "bw_mix",
    "color_grading",
    "vignette",
    "vignette_midpoint",
    "grain",
    "grain_size",
)
_DEFAULTS: dict[str, Any] = {
    name: field.default for name, field in DevelopSettings.model_fields.items()
}
ORIGINAL = DevelopSettings()


def _round_floats(value: Any) -> Any:
    if isinstance(value, float):
        return round(value, 4)
    if isinstance(value, dict):
        return {k: _round_floats(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_round_floats(v) for v in value]
    return value


def parse_settings(data: dict[str, Any] | None) -> DevelopSettings:
    """Load a stored recipe, upgrading older schema versions."""
    if not data:
        return ORIGINAL
    version = data.get("version", SCHEMA_VERSION)
    if version != SCHEMA_VERSION:
        raise ValueError(f"unsupported edit-settings version {version!r}")
    return DevelopSettings.model_validate(data)


def render_key(settings: DevelopSettings, engine_id: str) -> str:
    """Identifies a rendering: same recipe + same engine -> same pixels (for a given version)."""
    payload = json.dumps(
        {"engine": engine_id, "settings": settings.canonical()},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode()).hexdigest()


_LABELS: dict[str, str] = {
    "exposure": "Exposure",
    "white_balance": "White balance",
    "temperature": "Temperature",
    "tint": "Tint",
    "contrast": "Contrast",
    "highlights": "Highlights",
    "shadows": "Shadows",
    "saturation": "Saturation",
    "rotate": "Rotate",
    "flip_horizontal": "Flip",
    "straighten": "Straighten",
    "crop": "Crop",
    "lens_correction": "Lens correction",
    "whites": "Whites",
    "blacks": "Blacks",
    "vibrance": "Vibrance",
    "clarity": "Clarity",
    "texture": "Texture",
    "dehaze": "Dehaze",
    "sharpen_amount": "Sharpening",
    "sharpen_radius": "Sharpen radius",
    "sharpen_masking": "Sharpen masking",
    "noise_reduction": "Noise reduction",
    "color_noise_reduction": "Colour noise reduction",
    "hsl": "HSL",
    "tone_curve": "Tone curve",
    "monochrome": "Black & white",
    "bw_mix": "B&W mix",
    "color_grading": "Colour grading",
    "vignette": "Vignette",
    "vignette_midpoint": "Vignette midpoint",
    "grain": "Grain",
    "grain_size": "Grain size",
}


_UNSIGNED = frozenset(
    {
        "sharpen_amount",
        "sharpen_masking",
        "noise_reduction",
        "color_noise_reduction",
        "vignette_midpoint",
        "grain",
        "grain_size",
    }
)


def _format_value(field: str, value: Any) -> str:
    if field == "exposure":
        return f"{value:+.2f} EV"
    if field in ("rotate", "straighten"):
        return f"{value:g}°"
    if isinstance(value, bool):
        return "on" if value else "off"
    if field in ("sharpen_radius",):
        return f"{value:g} px"
    if isinstance(value, float):
        return f"{value:+g}" if field not in _UNSIGNED else f"{value:g}"
    if field == "white_balance":
        return "auto" if value == "auto" else "as shot"
    return ""


def describe_change(before: DevelopSettings, after: DevelopSettings) -> str:
    """Short history label such as "Exposure +0.50 EV" or "Contrast, Shadows"."""
    if after.is_original():
        return "Reset to original"
    old, new = before.canonical(), after.canonical()
    changed = [f for f in _LABELS if old.get(f) != new.get(f)]
    if not changed:
        return "No change"
    if len(changed) == 1:
        field = changed[0]
        value = getattr(after, field)
        text = _format_value(field, value) if value is not None else "removed"
        return f"{_LABELS[field]} {text}".strip()
    names = [_LABELS[f] for f in changed]
    return ", ".join(names[:3]) + (f" +{len(names) - 3}" if len(names) > 3 else "")
