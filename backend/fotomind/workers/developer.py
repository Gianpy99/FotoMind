"""Develop jobs (EPIC 6): render edit previews and write exports on the PC.

Originals are opened read-only. Exports go to ``FOTOMIND_EXPORT_DIR``, which must not lie
inside a storage root (so FotoMind never writes into a scanned folder, ADR-0007), and never
overwrite an existing file.
"""

import hashlib
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from fotomind.modules.editing.settings import parse_settings
from fotomind.modules.imaging.encode import encode, encode_jpeg
from fotomind.modules.imaging.engine import DevelopEngine, EngineUnavailableError, RenderRequest
from fotomind.modules.imaging.libraw import LibRawEngine
from fotomind.modules.imaging.rawtherapee import RawTherapeeEngine
from fotomind.modules.storage.paths import UnsafePathError, normalise_relative_path
from fotomind.workers.api import WorkerApi
from fotomind.workers.config import WorkerSettings

PREVIEW_QUALITY = 88
_engines: dict[str, DevelopEngine] = {}


class JobCancelledError(Exception):
    pass


def get_engine(engine_id: str, settings: WorkerSettings) -> DevelopEngine:
    # Kept for the worker's lifetime so LibRaw's decode cache survives between previews.
    if engine_id not in _engines:
        if engine_id == "libraw":
            _engines[engine_id] = LibRawEngine()
        elif engine_id == "rawtherapee":
            _engines[engine_id] = RawTherapeeEngine(settings.rawtherapee_cli)
        else:
            raise EngineUnavailableError(f"Unknown develop engine {engine_id!r}")
    return _engines[engine_id]


def _source_path(api: WorkerApi, settings: WorkerSettings, job: dict) -> Path:
    roots = {r["id"]: r for r in api.list_roots(settings.worker_host)}
    root = roots.get(job.get("storage_root_id") or "")
    if root is None:
        raise FileNotFoundError("Storage root not registered on this PC")
    try:
        relative = normalise_relative_path(job["params"]["relative_path"])
    except UnsafePathError as exc:
        raise FileNotFoundError(str(exc)) from exc
    path = Path(root["path"]) / Path(*relative.split("/"))
    if not path.is_file():
        raise FileNotFoundError(f"Original not reachable: {path}")
    return path


def _check(api: WorkerApi, job: dict, worker_id: str, message: str) -> None:
    if api.progress(job["id"], worker_id, 0, None, message):
        raise JobCancelledError


def _request(job: dict, source: Path, max_px: int | None) -> RenderRequest:
    return RenderRequest(
        source=source, settings=parse_settings(job["params"]["settings"]), max_px=max_px
    )


def run_render_job(
    api: WorkerApi,
    settings: WorkerSettings,
    worker_id: str,
    job: dict,
    echo: Callable[[str], None] = lambda _msg: None,
) -> dict:
    """Render a develop preview and upload it to the API."""
    params = job["params"]
    try:
        source = _source_path(api, settings, job)
        _check(api, job, worker_id, "Rendering preview")
        engine = get_engine(params["engine"], settings)
        rendered = engine.render(_request(job, source, int(params.get("max_px") or 2048)))
        jpeg = encode_jpeg(rendered.pixels, PREVIEW_QUALITY)
        api.put_edit_preview(
            params["session_id"], jpeg.data, params["render_key"], rendered.engine_version
        )
    except JobCancelledError:
        return api.complete(job["id"], worker_id, False, error="Cancelled")
    except (FileNotFoundError, EngineUnavailableError, ValueError) as exc:
        return api.complete(job["id"], worker_id, False, error=str(exc))
    echo(f"  preview {jpeg.width}x{jpeg.height} ({rendered.engine_version})")
    result = {
        "width": jpeg.width,
        "height": jpeg.height,
        "engine_version": rendered.engine_version,
        "warnings": rendered.warnings,
    }
    return api.complete(job["id"], worker_id, True, result=result)


def _slug(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-._")[:60] or "edit"


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
    except ValueError:
        return False
    return True


def export_dir_for(api: WorkerApi, settings: WorkerSettings) -> Path:
    target = settings.export_dir.expanduser().resolve()
    for root in api.list_roots(settings.worker_host):
        root_path = Path(root["path"]).expanduser().resolve()
        if _inside(target, root_path):
            raise ValueError(
                f"Export folder {target} is inside the storage root {root_path}; "
                "set FOTOMIND_EXPORT_DIR to a folder outside your photo library"
            )
    target.mkdir(parents=True, exist_ok=True)
    return target


def write_new_file(folder: Path, stem: str, extension: str, data: bytes) -> Path:
    """Write ``data`` under a name that does not exist yet (never overwrites)."""
    for n in range(1, 1000):
        name = f"{stem}{'' if n == 1 else f'-{n}'}{extension}"
        try:
            with (folder / name).open("xb") as fh:
                fh.write(data)
        except FileExistsError:
            continue
        return folder / name
    raise FileExistsError(f"Too many exports named {stem}")


def run_export_job(
    api: WorkerApi,
    settings: WorkerSettings,
    worker_id: str,
    job: dict,
    echo: Callable[[str], None] = lambda _msg: None,
) -> dict:
    """Render at export size, encode JPEG/TIFF and write it to the export folder."""
    params = job["params"]
    try:
        source = _source_path(api, settings, job)
        folder = export_dir_for(api, settings)
        _check(api, job, worker_id, "Rendering export")
        engine = get_engine(params["engine"], settings)
        rendered = engine.render(_request(job, source, params.get("max_px")))
        _check(api, job, worker_id, "Writing file")
        encoded = encode(
            rendered.pixels,
            params.get("format", "jpeg"),
            bit_depth=int(params.get("bit_depth", 8)),
            quality=int(params.get("quality", 92)),
        )
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        stem = f"{_slug(source.stem)}_{_slug(params.get('session_name') or 'edit')}_{stamp}"
        path = write_new_file(folder, stem, encoded.extension, encoded.data)
    except JobCancelledError:
        return api.complete(job["id"], worker_id, False, error="Cancelled")
    except (OSError, EngineUnavailableError, ValueError) as exc:
        return api.complete(job["id"], worker_id, False, error=str(exc))
    echo(f"  exported {path} ({encoded.width}x{encoded.height})")
    export = {
        "path": str(path),
        "format": encoded.format,
        "bit_depth": encoded.bit_depth,
        "colour_space": encoded.colour_space,
        "quality": encoded.quality,
        "width": encoded.width,
        "height": encoded.height,
        "size_bytes": len(encoded.data),
        "sha256": hashlib.sha256(encoded.data).hexdigest(),
        "engine": rendered.engine_id,
        "engine_version": rendered.engine_version,
        "warnings": rendered.warnings,
    }
    return api.complete(job["id"], worker_id, True, result={"export": export})
