"""Engine-agnostic, versioned development settings (DEV-001/004, ADR-0004).

A recipe describes intent (exposure, white balance, tone, colour, geometry), never pixels, so
any engine adapter can render it. Sliders are relative (-100..100, 0 = unchanged) because
engines disagree on absolute scales. When the meaning of a stored field changes, bump
``SCHEMA_VERSION`` and teach ``parse_settings`` to upgrade older recipes.
"""

import hashlib
import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION = 1

Slider = Annotated[float, Field(ge=-100, le=100)]
Fraction = Annotated[float, Field(ge=0, le=1)]
MIN_CROP = 0.02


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

    @field_validator("crop")
    @classmethod
    def _full_crop_is_none(cls, value: Crop | None) -> Crop | None:
        return None if value is not None and value.is_full() else value

    def is_original(self) -> bool:
        return self == ORIGINAL

    def canonical(self) -> dict[str, Any]:
        """Stable JSON form: rounded floats so equal-looking recipes hash identically."""
        data = self.model_dump(mode="json")
        return _round_floats(data)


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
}


def _format_value(field: str, value: Any) -> str:
    if field == "exposure":
        return f"{value:+.2f} EV"
    if field in ("rotate", "straighten"):
        return f"{value:g}°"
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, float):
        return f"{value:+g}"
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
