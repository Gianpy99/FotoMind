"""Built-in engine: LibRaw (rawpy) demosaic for RAW, Pillow/tifffile for rendered files, then
FotoMind's NumPy pipeline. Originals are opened read-only (ADR-0007)."""

import threading
from collections import OrderedDict
from pathlib import Path

import numpy as np

from fotomind.modules.editing.settings import DevelopSettings
from fotomind.modules.imaging.engine import Rendered, RenderRequest, UnsupportedSourceError
from fotomind.modules.imaging.lens import correct_lens, lensfun_version
from fotomind.modules.imaging.pipeline import (
    PIPELINE_VERSION,
    develop,
    grey_world_gains,
    srgb_to_linear,
    straighten_crop_factor,
)

RAW_SUFFIXES = frozenset({".cr2", ".cr3", ".arw", ".nef", ".dng", ".raf", ".orf", ".rw2"})
IMAGE_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".tif", ".tiff"})
_CacheKey = tuple[str, int, int, str, int, bool]
_Decoded = tuple[np.ndarray, list[str]]


def _detail_needed(settings: DevelopSettings, max_px: int) -> float:
    """Source long-edge pixels needed so the cropped output still reaches ``max_px``."""
    extent = 1.0
    if settings.crop is not None:
        extent = min(
            settings.crop.right - settings.crop.left, settings.crop.bottom - settings.crop.top
        )
    if settings.straighten:
        extent *= straighten_crop_factor(1, 1, settings.straighten)
    return max_px / max(extent, 0.02)


def _to_float(arr: np.ndarray) -> np.ndarray:
    if arr.dtype == np.uint8:
        out = arr.astype(np.float32) / 255
    elif arr.dtype == np.uint16:
        out = arr.astype(np.float32) / 65535
    else:
        out = arr.astype(np.float32)
        peak = float(out.max()) if out.size else 0.0
        if peak > 1:
            out /= peak
    if out.ndim == 2:
        out = np.repeat(out[..., None], 3, axis=-1)
    return np.ascontiguousarray(out[..., :3])


def decode_raw(path: Path, white_balance: str, max_px: int | None, settings: DevelopSettings):
    """Scene-linear sRGB from LibRaw (camera orientation applied)."""
    import rawpy

    with rawpy.imread(str(path)) as raw:
        long_edge = max(raw.sizes.width, raw.sizes.height)
        half = max_px is not None and long_edge / 2 >= _detail_needed(settings, max_px)
        rgb = raw.postprocess(
            half_size=half,
            use_camera_wb=white_balance == "as_shot",
            use_auto_wb=white_balance == "auto",
            output_color=rawpy.ColorSpace.sRGB,
            gamma=(1, 1),
            no_auto_bright=True,
            output_bps=16,
            # Clip, not Blend: Blend rescales the image ~1.4 EV darker and leaves clipped
            # highlights magenta (seen on real CR2 files).
            highlight_mode=rawpy.HighlightMode.Clip,
        )
    return _to_float(rgb)


def _decode_tiff(path: Path) -> np.ndarray | None:
    try:
        import tifffile

        arr = tifffile.imread(path)
    except Exception:
        return None
    if arr.ndim == 3 and arr.shape[0] in (3, 4) and arr.shape[-1] not in (3, 4):
        arr = np.moveaxis(arr, 0, -1)  # planar -> interleaved
    if arr.ndim not in (2, 3):
        return None
    return _to_float(arr)


def decode_image(path: Path, white_balance: str, max_px: int | None, settings: DevelopSettings):
    """Scene-linear sRGB from an already-rendered file (JPEG/PNG/TIFF, EXIF-oriented)."""
    from PIL import Image, ImageOps

    encoded = None
    if path.suffix.lower() in (".tif", ".tiff"):
        # tifffile keeps 16-bit scans at full precision (Pillow would truncate them).
        encoded = _decode_tiff(path)
    if encoded is None:
        with Image.open(path) as im:
            if max_px is not None and im.format == "JPEG":
                need = round(_detail_needed(settings, max_px))
                im.draft("RGB", (need, need))
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA", "P", "PA"):
                rgba = im.convert("RGBA")
                flat = Image.new("RGB", rgba.size, (255, 255, 255))
                flat.paste(rgba, mask=rgba.getchannel("A"))
                im = flat
            elif im.mode not in ("RGB", "L", "I;16", "I;16B", "I;16L", "I", "F"):
                im = im.convert("RGB")
            arr = np.asarray(im)
            if im.mode.startswith("I;16"):
                arr = arr.astype(np.uint16)
            encoded = _to_float(arr)
    linear = srgb_to_linear(encoded)
    if white_balance == "auto":
        linear = linear * grey_world_gains(linear)
    return linear


class LibRawEngine:
    engine_id = "libraw"

    def __init__(self, cache_size: int = 2) -> None:
        # Decoded preview-size sources, so slider tweaks do not re-demosaic the RAW each time.
        self._cache: OrderedDict[_CacheKey, _Decoded] = OrderedDict()
        self._cache_size = cache_size
        self._lock = threading.Lock()

    def version(self) -> str:
        try:
            import rawpy

            libraw = ".".join(str(p) for p in rawpy.libraw_version)
            version = (
                f"fotomind-pipeline {PIPELINE_VERSION}; rawpy {rawpy.__version__}; LibRaw {libraw}"
            )
        except ImportError:
            version = f"fotomind-pipeline {PIPELINE_VERSION}"
        lensfun = lensfun_version()
        return f"{version}; Lensfun {lensfun}" if lensfun else version

    def _decode(self, request: RenderRequest) -> _Decoded:
        """Scene-linear source, lens-corrected when the recipe asks for it (plus warnings)."""
        source, settings, max_px = request.source, request.settings, request.max_px
        suffix = source.suffix.lower()
        if suffix in RAW_SUFFIXES:
            decoder = decode_raw
        elif suffix in IMAGE_SUFFIXES:
            decoder = decode_image
        else:
            raise UnsupportedSourceError(f"LibRaw engine cannot develop {source.name}")

        def load() -> _Decoded:
            linear = decoder(source, settings.white_balance, max_px, settings)
            if settings.lens_correction:
                return correct_lens(linear, source)
            return linear, []

        if max_px is None:
            return load()
        stat = source.stat()
        need = round(_detail_needed(settings, max_px))
        key = (
            str(source),
            stat.st_mtime_ns,
            stat.st_size,
            settings.white_balance,
            need,
            settings.lens_correction,
        )
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
                return cached
        decoded = load()
        with self._lock:
            self._cache[key] = decoded
            while len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
        return decoded

    def decode(self, source: Path, max_px: int | None) -> np.ndarray:
        """Scene-linear pixels with the camera white balance (shares the preview cache)."""
        request = RenderRequest(source=source, settings=DevelopSettings(), max_px=max_px)
        return self._decode(request)[0]

    def render(self, request: RenderRequest) -> Rendered:
        linear, warnings = self._decode(request)
        scene_referred = request.source.suffix.lower() in RAW_SUFFIXES
        pixels = develop(linear, request.settings, request.max_px, scene_referred=scene_referred)
        return Rendered(
            pixels=pixels,
            engine_id=self.engine_id,
            engine_version=self.version(),
            warnings=list(warnings),
        )
