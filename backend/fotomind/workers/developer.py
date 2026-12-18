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

import httpx

from fotomind.modules.editing.settings import parse_settings
from fotomind.modules.imaging.auto import AUTO_FIELDS, auto_settings, read_iso
from fotomind.modules.imaging.encode import Encoded, encode, encode_jpeg, encode_thumbnail
from fotomind.modules.imaging.engine import (
    DevelopEngine,
    EngineUnavailableError,
    Rendered,
    RenderRequest,
)
from fotomind.modules.imaging.libraw import RAW_SUFFIXES, LibRawEngine
from fotomind.modules.imaging.rawtherapee import RawTherapeeEngine
from fotomind.modules.storage.paths import UnsafePathError, normalise_relative_path
from fotomind.workers.api import WorkerApi
from fotomind.workers.config import WorkerSettings

PREVIEW_QUALITY = 88
PREVIEW_PX = 2048
THUMBNAIL_QUALITY = 82
AUTO_BATCH = 50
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


def _upload_preview(
    api: WorkerApi, session_id: str, rendered: Rendered, render_key: str, thumb_px: int
) -> Encoded:
    """Upload the develop preview and a tile-sized copy for the Library."""
    jpeg = encode_jpeg(rendered.pixels, PREVIEW_QUALITY)
    api.put_edit_preview(session_id, jpeg.data, render_key, rendered.engine_version)
    thumb = encode_thumbnail(rendered.pixels, thumb_px, THUMBNAIL_QUALITY)
    api.put_edit_thumbnail(session_id, thumb.data)
    return jpeg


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
        jpeg = _upload_preview(
            api, params["session_id"], rendered, params["render_key"], settings.thumbnail_px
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


def run_analyse_job(
    api: WorkerApi,
    settings: WorkerSettings,
    worker_id: str,
    job: dict,
    echo: Callable[[str], None] = lambda _msg: None,
) -> dict:
    """Work out the "Auto" settings of one photo and return them in the job result."""
    try:
        source = _source_path(api, settings, job)
        _check(api, job, worker_id, "Analysing")
        engine = get_engine("libraw", settings)
        assert isinstance(engine, LibRawEngine)
        raw = source.suffix.lower() in RAW_SUFFIXES
        recipe = auto_settings(
            engine.decode(source, PREVIEW_PX), raw=raw, iso=read_iso(source) if raw else None
        )
    except JobCancelledError:
        return api.complete(job["id"], worker_id, False, error="Cancelled")
    except (FileNotFoundError, EngineUnavailableError, ValueError) as exc:
        return api.complete(job["id"], worker_id, False, error=str(exc))
    values = recipe.model_dump(mode="json")
    echo(f"  auto settings for {source.name}")
    result = {"settings": {k: values[k] for k in AUTO_FIELDS}}
    return api.complete(job["id"], worker_id, True, result=result)


def _auto_one(
    api: WorkerApi, engine: LibRawEngine, asset_id: str, path: Path, thumb_px: int
) -> bool:
    """Analyse, record the "Auto" version and upload its preview; False if edited meanwhile."""
    raw = path.suffix.lower() in RAW_SUFFIXES
    iso = read_iso(path) if raw else None
    recipe = auto_settings(engine.decode(path, PREVIEW_PX), raw=raw, iso=iso)
    created = api.create_auto_edit(asset_id, recipe.model_dump(mode="json"))
    if created is None:
        return False
    rendered = engine.render(RenderRequest(source=path, settings=recipe, max_px=PREVIEW_PX))
    _upload_preview(api, created["session_id"], rendered, created["render_key"], thumb_px)
    return True


def run_auto_develop_job(
    api: WorkerApi,
    settings: WorkerSettings,
    worker_id: str,
    job: dict,
    echo: Callable[[str], None] = lambda _msg: None,
) -> dict:
    """Give each unedited photo an analysed starting edit ("Auto" version + preview).

    A photo that fails (unreadable, offline...) is counted and skipped; API errors abort.
    """
    asset_ids: list[str] = list(job["params"].get("asset_ids") or [])
    total = len(asset_ids)
    roots = {r["id"]: Path(r["path"]) for r in api.list_roots(settings.worker_host)}
    engine = get_engine("libraw", settings)
    assert isinstance(engine, LibRawEngine)
    developed = skipped = errors = 0
    samples: list[str] = []
    for start in range(0, total, AUTO_BATCH):
        if api.progress(job["id"], worker_id, start, total, "Auto developing"):
            return api.complete(job["id"], worker_id, False, error="Cancelled")
        for source in api.auto_develop_sources(asset_ids[start : start + AUTO_BATCH]):
            root = roots.get(source.get("storage_root_id") or "")
            if source.get("skip") or root is None:
                skipped += 1
                continue
            try:
                relative = normalise_relative_path(source["relative_path"])
                path = root / Path(*relative.split("/"))
                if _auto_one(api, engine, source["asset_id"], path, settings.thumbnail_px):
                    developed += 1
                else:
                    skipped += 1
            except httpx.HTTPError:
                raise
            except Exception as exc:  # one bad file must not stop the batch
                errors += 1
                if len(samples) < 5:
                    samples.append(f"{source['relative_path']}: {exc}")
    echo(f"  auto developed {developed}, skipped {skipped}, errors {errors}")
    result = {
        "developed": developed,
        "skipped": skipped,
        "errors": errors,
        "error_samples": samples,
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
