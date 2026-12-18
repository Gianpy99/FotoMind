"""RAW engine port (ADR-0004): every development engine renders a recipe the same way.

Adapters run on the Windows worker only, never on the Pi. ``render`` returns display-ready
sRGB pixels; encoding to JPEG/TIFF is shared (``imaging.encode``) so exports record the same
metadata whatever engine produced them.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import numpy as np

from fotomind.modules.editing.settings import DevelopSettings

COLOUR_SPACE = "sRGB"


class EngineUnavailableError(RuntimeError):
    """The engine is not installed or not configured on this worker."""


class UnsupportedSourceError(ValueError):
    """The engine cannot decode this file."""


@dataclass(frozen=True)
class RenderRequest:
    source: Path
    settings: DevelopSettings
    # Longest edge of the output after cropping; None renders at full resolution.
    max_px: int | None = None


@dataclass
class Rendered:
    # H x W x 3 float32, sRGB-encoded, 0..1.
    pixels: np.ndarray
    engine_id: str
    engine_version: str
    colour_space: str = COLOUR_SPACE
    # Requested adjustments the engine could not apply (e.g. lens correction without profiles).
    warnings: list[str] = field(default_factory=list)

    @property
    def width(self) -> int:
        return int(self.pixels.shape[1])

    @property
    def height(self) -> int:
        return int(self.pixels.shape[0])


class DevelopEngine(Protocol):
    engine_id: str

    def version(self) -> str: ...

    def render(self, request: RenderRequest) -> Rendered: ...


@dataclass(frozen=True)
class EngineInfo:
    id: str
    label: str
    lens_correction: bool
    description: str


ENGINES: dict[str, EngineInfo] = {
    "libraw": EngineInfo(
        id="libraw",
        label="LibRaw",
        lens_correction=False,
        description="rawpy/LibRaw demosaic + FotoMind tone pipeline (built in).",
    ),
    "rawtherapee": EngineInfo(
        id="rawtherapee",
        label="RawTherapee",
        lens_correction=True,
        description="rawtherapee-cli with a generated profile; needs RawTherapee on the PC.",
    ),
}
DEFAULT_ENGINE = "libraw"
