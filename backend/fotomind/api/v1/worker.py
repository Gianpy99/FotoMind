"""Endpoints for the PC worker (portal auth + X-FotoMind-Worker-Token).

The worker sends metadata and small JPEG thumbnails only; originals never leave the PC.
"""

import logging
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import exists, select

from fotomind.api.deps import (
    DbDep,
    EditPreviewsDep,
    EditThumbsDep,
    PreviewsDep,
    SettingsDep,
    ThumbsDep,
    WorkerDep,
)
from fotomind.api.v1.develop import AUTO_SESSION_NAME, develop_source, unedited_photos
from fotomind.api.v1.schemas import JobOut, StorageRootOut, thumbnail_url
from fotomind.api.v1.storage import roots_with_counts
from fotomind.application import jobs as job_service
from fotomind.domain.enums import JobStatus, JobType
from fotomind.infrastructure.db.models import (
    AssetEmbedding,
    EditExport,
    EditSession,
    Job,
    MediaAsset,
    MediaFile,
    StorageRoot,
)
from fotomind.modules.editing import history
from fotomind.modules.editing.settings import DevelopSettings, render_key
from fotomind.modules.imaging.engine import DEFAULT_ENGINE
from fotomind.modules.library.ingest import (
    IngestBatch,
    IngestResult,
    finish_scan,
    ingest_batch,
    mark_root_offline,
)
from fotomind.modules.search.vectors import pack_vector
from fotomind.modules.storage.thumbnails import InvalidThumbnailError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/worker", tags=["worker"])

Host = Annotated[str, StringConstraints(min_length=1, max_length=255, strip_whitespace=True)]
CLAIM_POLL_S = 0.5


class RegisterRoot(BaseModel):
    host: Host
    path: Annotated[str, StringConstraints(min_length=1, max_length=4096)]
    label: Annotated[str, StringConstraints(min_length=1, max_length=200, strip_whitespace=True)]
    volume_id: Annotated[str, StringConstraints(max_length=64)] | None = None


class RelocateRoot(BaseModel):
    """The folder moved (new drive letter, renamed parent): keep its catalogue, change the path."""

    path: Annotated[str, StringConstraints(min_length=1, max_length=4096)]
    volume_id: Annotated[str, StringConstraints(max_length=64)] | None = None


class KnownFile(BaseModel):
    relative_path: str
    size_bytes: int
    mtime: datetime
    needs_thumbnail: bool
    needs_preview: bool = False
    extractor_version: int = 0


class ClaimRequest(BaseModel):
    host: Host
    worker_id: Annotated[str, StringConstraints(min_length=1, max_length=255)]
    job_types: list[str] | None = None
    # Long-poll: wait up to this many seconds for a job instead of answering 204 at once, so
    # develop previews start within a second of being requested.
    wait_s: float = Field(default=0, ge=0, le=25)


class ProgressReport(BaseModel):
    worker_id: str
    done: int = Field(ge=0)
    total: int | None = Field(default=None, ge=0)
    message: Annotated[str, StringConstraints(max_length=1000)] | None = None


class ProgressAck(BaseModel):
    cancel_requested: bool


class CompleteReport(BaseModel):
    worker_id: str
    succeeded: bool
    error: str | None = None
    result: dict[str, Any] = Field(default_factory=dict)
    # The storage root could not be reached (disk unplugged): files become offline, not missing.
    root_offline: bool = False


class ThumbnailStored(BaseModel):
    sha256: str


class PendingEmbedding(BaseModel):
    asset_id: uuid.UUID
    thumbnail_url: str


class EmbeddingUpload(BaseModel):
    model_id: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    vector: Annotated[list[float], Field(min_length=16, max_length=4096)]


class EmbeddingStored(BaseModel):
    asset_id: uuid.UUID
    model_id: str
    dim: int


class CaptionUpload(BaseModel):
    model_id: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    caption: Annotated[str, StringConstraints(min_length=1, max_length=1000, strip_whitespace=True)]


class CaptionStored(BaseModel):
    asset_id: uuid.UUID
    model_id: str


class ExportRecord(BaseModel):
    """What an ``export_edit`` job reports in ``result["export"]`` (DEV-007)."""

    path: Annotated[str, StringConstraints(min_length=1, max_length=4096)]
    format: Literal["jpeg", "tiff"]
    bit_depth: Literal[8, 16]
    colour_space: Annotated[str, StringConstraints(max_length=40)]
    quality: int | None = None
    width: int = Field(ge=1)
    height: int = Field(ge=1)
    size_bytes: int = Field(ge=1)
    sha256: Annotated[str, StringConstraints(min_length=64, max_length=64)]
    engine: Annotated[str, StringConstraints(max_length=40)]
    engine_version: Annotated[str, StringConstraints(max_length=200)]
    warnings: list[str] = Field(default_factory=list)


def _record_export(db: DbDep, job: Job, result: dict[str, Any]) -> None:
    try:
        record = ExportRecord.model_validate(result.get("export") or {})
    except ValueError as exc:
        logger.warning("export.invalid_result", extra={"job_id": str(job.id), "error": str(exc)})
        return
    session_id = job.params.get("session_id")
    session = db.get(EditSession, uuid.UUID(session_id)) if session_id else None
    db.add(
        EditExport(
            asset_id=uuid.UUID(job.params["asset_id"]),
            session_id=session.id if session else None,
            job_id=job.id,
            step_seq=int(job.params.get("step_seq", 0)),
            settings=job.params.get("settings") or {},
            engine=record.engine,
            engine_version=record.engine_version,
            format=record.format,
            bit_depth=record.bit_depth,
            colour_space=record.colour_space,
            quality=record.quality,
            width=record.width,
            height=record.height,
            host=job.host or "",
            path=record.path,
            size_bytes=record.size_bytes,
            sha256=record.sha256,
            warnings=record.warnings,
            created_by=job.requested_by,
        )
    )


class AutoSourcesRequest(BaseModel):
    asset_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class AutoSource(BaseModel):
    asset_id: uuid.UUID
    storage_root_id: uuid.UUID | None = None
    relative_path: str | None = None
    # Why the photo is not auto-developed (already edited, offline, not a photo...).
    skip: str | None = None


class AutoEditCreate(BaseModel):
    settings: DevelopSettings


class AutoEditCreated(BaseModel):
    session_id: uuid.UUID
    render_key: str


def _root_or_404(db: DbDep, root_id: uuid.UUID) -> StorageRoot:
    root = db.get(StorageRoot, root_id)
    if root is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Storage root not found")
    return root


def _job_or_404(db: DbDep, job_id: uuid.UUID) -> Job:
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found")
    return job


@router.post("/storage-roots", response_model=StorageRootOut)
def register_root(body: RegisterRoot, db: DbDep, _worker: WorkerDep) -> StorageRootOut:
    """Idempotent on (host, path): re-registering updates the label and volume id."""
    root = db.scalar(
        select(StorageRoot).where(StorageRoot.host == body.host, StorageRoot.path == body.path)
    )
    if root is None:
        root = StorageRoot(host=body.host, path=body.path)
        db.add(root)
    root.label = body.label
    root.volume_id = body.volume_id
    db.commit()
    return next(r for r in roots_with_counts(db, body.host) if r.id == root.id)


@router.get("/storage-roots", response_model=list[StorageRootOut])
def list_host_roots(host: str, db: DbDep, _worker: WorkerDep) -> list[StorageRootOut]:
    return roots_with_counts(db, host)


@router.patch("/storage-roots/{root_id}", response_model=StorageRootOut)
def relocate_root(
    root_id: uuid.UUID, body: RelocateRoot, db: DbDep, _worker: WorkerDep
) -> StorageRootOut:
    root = _root_or_404(db, root_id)
    clash = db.scalar(
        select(StorageRoot.id).where(
            StorageRoot.host == root.host, StorageRoot.path == body.path, StorageRoot.id != root.id
        )
    )
    if clash is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Another root already uses that path")
    root.path = body.path
    if body.volume_id is not None:
        root.volume_id = body.volume_id
    db.commit()
    logger.info("root.relocated", extra={"root_id": str(root.id), "path": root.path})
    return next(r for r in roots_with_counts(db, root.host) if r.id == root.id)


@router.get("/storage-roots/{root_id}/files", response_model=list[KnownFile])
def known_files(root_id: uuid.UUID, db: DbDep, _worker: WorkerDep) -> list[KnownFile]:
    """What the catalogue already knows, so the worker can skip unchanged files."""
    _root_or_404(db, root_id)
    rows = db.execute(
        select(
            MediaFile.relative_path,
            MediaFile.size_bytes,
            MediaFile.mtime,
            MediaAsset.thumbnail_sha256,
            MediaAsset.preview_sha256,
            MediaAsset.extractor_version,
        )
        .join(MediaAsset, MediaAsset.id == MediaFile.asset_id)
        .where(MediaFile.storage_root_id == root_id)
    )
    return [
        KnownFile(
            relative_path=p,
            size_bytes=s,
            mtime=m,
            needs_thumbnail=t is None,
            needs_preview=pv is None,
            extractor_version=v,
        )
        for p, s, m, t, pv, v in rows
    ]


@router.post("/storage-roots/{root_id}/ingest", response_model=IngestResult)
def ingest(
    root_id: uuid.UUID,
    body: IngestBatch,
    db: DbDep,
    thumbs: ThumbsDep,
    previews: PreviewsDep,
    settings: SettingsDep,
    _worker: WorkerDep,
) -> IngestResult:
    root = _root_or_404(db, root_id)
    result = ingest_batch(db, root, body, datetime.now(UTC))
    if settings.auto_develop_on_import and result.new_asset_ids:
        new_photos = unedited_photos(db, result.new_asset_ids)
        if new_photos:
            job_service.queue_auto_develop(db, new_photos, "auto-import", on_import=True)
    db.commit()
    for asset_id in result.orphaned_asset_ids:
        thumbs.delete(asset_id)
        previews.delete(asset_id)
    return result


@router.put(
    "/assets/{asset_id}/thumbnail",
    response_model=ThumbnailStored,
    openapi_extra={"requestBody": {"required": True, "content": {"image/jpeg": {"schema": {}}}}},
)
async def upload_thumbnail(
    asset_id: uuid.UUID,
    request: Request,
    db: DbDep,
    thumbs: ThumbsDep,
    settings: SettingsDep,
    _worker: WorkerDep,
) -> ThumbnailStored:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > settings.thumbnail_max_bytes:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Thumbnail too large")
    asset = db.get(MediaAsset, asset_id)
    if asset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Asset not found")
    data = await request.body()
    try:
        sha = thumbs.save(asset_id, data, settings.thumbnail_max_bytes)
    except InvalidThumbnailError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    asset.thumbnail_sha256 = sha
    db.commit()
    return ThumbnailStored(sha256=sha)


@router.put(
    "/assets/{asset_id}/preview",
    response_model=ThumbnailStored,
    openapi_extra={"requestBody": {"required": True, "content": {"image/jpeg": {"schema": {}}}}},
)
async def upload_preview(
    asset_id: uuid.UUID,
    request: Request,
    db: DbDep,
    previews: PreviewsDep,
    settings: SettingsDep,
    _worker: WorkerDep,
) -> ThumbnailStored:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > settings.preview_max_bytes:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Preview too large")
    asset = db.get(MediaAsset, asset_id)
    if asset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Asset not found")
    data = await request.body()
    try:
        sha = previews.save(asset_id, data, settings.preview_max_bytes)
    except InvalidThumbnailError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    asset.preview_sha256 = sha
    db.commit()
    return ThumbnailStored(sha256=sha)


@router.put(
    "/edit-sessions/{session_id}/preview",
    response_model=ThumbnailStored,
    openapi_extra={"requestBody": {"required": True, "content": {"image/jpeg": {"schema": {}}}}},
)
async def upload_edit_preview(
    session_id: uuid.UUID,
    render_key: Annotated[str, StringConstraints(min_length=64, max_length=64)],
    engine_version: Annotated[str, StringConstraints(max_length=200)],
    request: Request,
    db: DbDep,
    previews: EditPreviewsDep,
    settings: SettingsDep,
    _worker: WorkerDep,
) -> ThumbnailStored:
    """A rendered develop preview; ``render_key`` says which settings it shows."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > settings.preview_max_bytes:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Preview too large")
    session = db.get(EditSession, session_id)
    if session is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Edit version not found")
    data = await request.body()
    try:
        sha = previews.save(session_id, data, settings.preview_max_bytes)
    except InvalidThumbnailError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    session.preview_sha256 = sha
    session.preview_key = render_key
    session.preview_engine_version = engine_version
    session.preview_rendered_at = datetime.now(UTC)
    db.commit()
    return ThumbnailStored(sha256=sha)


@router.put(
    "/edit-sessions/{session_id}/thumbnail",
    response_model=ThumbnailStored,
    openapi_extra={"requestBody": {"required": True, "content": {"image/jpeg": {"schema": {}}}}},
)
async def upload_edit_thumbnail(
    session_id: uuid.UUID,
    request: Request,
    db: DbDep,
    thumbs: EditThumbsDep,
    settings: SettingsDep,
    _worker: WorkerDep,
) -> ThumbnailStored:
    """A Library-tile sized copy of the version's latest preview."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > settings.thumbnail_max_bytes:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Thumbnail too large")
    session = db.get(EditSession, session_id)
    if session is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Edit version not found")
    data = await request.body()
    try:
        sha = thumbs.save(session_id, data, settings.thumbnail_max_bytes)
    except InvalidThumbnailError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    session.thumbnail_sha256 = sha
    db.commit()
    return ThumbnailStored(sha256=sha)


@router.post("/auto-develop/sources", response_model=list[AutoSource])
def auto_develop_sources(
    body: AutoSourcesRequest, db: DbDep, _worker: WorkerDep
) -> list[AutoSource]:
    """Where each original lives, or why it should be skipped (checked when it is processed,
    so photos edited after the job was queued are left alone)."""
    todo = set(unedited_photos(db, body.asset_ids))
    out: list[AutoSource] = []
    for asset_id in body.asset_ids:
        asset = db.get(MediaAsset, asset_id)
        if asset is None:
            out.append(AutoSource(asset_id=asset_id, skip="Asset not found"))
            continue
        if asset_id not in todo:
            out.append(AutoSource(asset_id=asset_id, skip="Already edited or not a photo"))
            continue
        try:
            file, root = develop_source(db, asset)
        except HTTPException as exc:
            out.append(AutoSource(asset_id=asset_id, skip=str(exc.detail)))
            continue
        out.append(
            AutoSource(asset_id=asset_id, storage_root_id=root.id, relative_path=file.relative_path)
        )
    return out


@router.post(
    "/assets/{asset_id}/auto-edit",
    response_model=AutoEditCreated,
    status_code=status.HTTP_201_CREATED,
    responses={409: {"description": "The photo was edited meanwhile"}},
)
def create_auto_edit(
    asset_id: uuid.UUID, body: AutoEditCreate, db: DbDep, _worker: WorkerDep
) -> AutoEditCreated:
    """Record the worker's auto settings as an "Auto" version (only if still unedited)."""
    asset = db.get(MediaAsset, asset_id)
    if asset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Asset not found")
    if not unedited_photos(db, [asset_id]):
        raise HTTPException(status.HTTP_409_CONFLICT, "The photo already has an edit")
    session = history.create_session(
        db,
        asset,
        name=AUTO_SESSION_NAME,
        engine=DEFAULT_ENGINE,
        settings=body.settings,
        created_by="auto",
        label="Auto",
    )
    db.commit()
    return AutoEditCreated(
        session_id=session.id, render_key=render_key(body.settings, DEFAULT_ENGINE)
    )


@router.get("/embeddings/pending", response_model=list[PendingEmbedding])
def pending_embeddings(
    model_id: Annotated[str, StringConstraints(min_length=1, max_length=120)],
    db: DbDep,
    _worker: WorkerDep,
    limit: int = 50,
) -> list[PendingEmbedding]:
    """Assets that have a thumbnail but no semantic embedding for ``model_id`` yet."""
    capped = max(1, min(limit, 200))
    already = exists().where(
        AssetEmbedding.asset_id == MediaAsset.id, AssetEmbedding.model_id == model_id
    )
    rows = db.scalars(
        select(MediaAsset)
        .where(MediaAsset.thumbnail_sha256.is_not(None), ~already)
        .order_by(MediaAsset.sort_at.desc(), MediaAsset.id.desc())
        .limit(capped)
    )
    out: list[PendingEmbedding] = []
    for asset in rows:
        url = thumbnail_url(asset)
        if url:
            out.append(PendingEmbedding(asset_id=asset.id, thumbnail_url=url))
    return out


@router.put("/assets/{asset_id}/embedding", response_model=EmbeddingStored)
def upload_embedding(
    asset_id: uuid.UUID, body: EmbeddingUpload, db: DbDep, _worker: WorkerDep
) -> EmbeddingStored:
    asset = db.get(MediaAsset, asset_id)
    if asset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Asset not found")
    try:
        blob = pack_vector(body.vector)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    row = db.get(AssetEmbedding, (asset_id, body.model_id))
    if row is None:
        row = AssetEmbedding(
            asset_id=asset_id, model_id=body.model_id, dim=len(body.vector), vector=blob
        )
        db.add(row)
    else:
        row.dim = len(body.vector)
        row.vector = blob
    db.commit()
    return EmbeddingStored(asset_id=asset_id, model_id=body.model_id, dim=len(body.vector))


@router.get("/captions/pending", response_model=list[PendingEmbedding])
def pending_captions(
    db: DbDep,
    _worker: WorkerDep,
    limit: int = 50,
) -> list[PendingEmbedding]:
    """Assets that have a thumbnail but no AI caption yet."""
    capped = max(1, min(limit, 200))
    rows = db.scalars(
        select(MediaAsset)
        .where(MediaAsset.thumbnail_sha256.is_not(None), MediaAsset.ai_caption.is_(None))
        .order_by(MediaAsset.sort_at.desc(), MediaAsset.id.desc())
        .limit(capped)
    )
    out: list[PendingEmbedding] = []
    for asset in rows:
        url = thumbnail_url(asset)
        if url:
            out.append(PendingEmbedding(asset_id=asset.id, thumbnail_url=url))
    return out


@router.put("/assets/{asset_id}/caption", response_model=CaptionStored)
def upload_caption(
    asset_id: uuid.UUID, body: CaptionUpload, db: DbDep, _worker: WorkerDep
) -> CaptionStored:
    asset = db.get(MediaAsset, asset_id)
    if asset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Asset not found")
    asset.ai_caption = body.caption
    asset.ai_caption_model = body.model_id
    db.commit()
    return CaptionStored(asset_id=asset_id, model_id=body.model_id)


@router.post(
    "/jobs/claim",
    response_model=JobOut,
    responses={204: {"description": "No job available"}},
)
def claim_job(
    body: ClaimRequest, db: DbDep, settings: SettingsDep, _worker: WorkerDep
) -> JobOut | Response:
    deadline = time.monotonic() + body.wait_s
    while True:
        job = job_service.claim_next(
            db,
            host=body.host,
            worker_id=body.worker_id,
            now=datetime.now(UTC),
            stale_after=timedelta(seconds=settings.job_stale_after_s),
            job_types=body.job_types,
        )
        if job is not None:
            break
        db.rollback()
        if time.monotonic() >= deadline:
            return Response(status_code=status.HTTP_204_NO_CONTENT)
        time.sleep(CLAIM_POLL_S)
    db.commit()
    logger.info("job.claimed", extra={"job_id": str(job.id), "worker_id": body.worker_id})
    return JobOut.model_validate(job)


@router.post("/jobs/{job_id}/progress", response_model=ProgressAck)
def job_progress(
    job_id: uuid.UUID, body: ProgressReport, db: DbDep, _worker: WorkerDep
) -> ProgressAck:
    job = _job_or_404(db, job_id)
    try:
        cancel = job_service.report_progress(
            job, body.worker_id, body.done, body.total, body.message, datetime.now(UTC)
        )
    except job_service.JobConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    db.commit()
    return ProgressAck(cancel_requested=cancel)


@router.post("/jobs/{job_id}/complete", response_model=JobOut)
def job_complete(
    job_id: uuid.UUID,
    body: CompleteReport,
    db: DbDep,
    thumbs: ThumbsDep,
    previews: PreviewsDep,
    _worker: WorkerDep,
) -> JobOut:
    job = _job_or_404(db, job_id)
    now = datetime.now(UTC)
    result = dict(body.result)
    was_running = job.status == JobStatus.RUNNING
    try:
        job_service.complete(job, body.worker_id, body.succeeded, body.error, result, now)
    except job_service.JobConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc

    root = db.get(StorageRoot, job.storage_root_id) if job.storage_root_id else None
    removed_assets: list[uuid.UUID] = []
    if job.job_type == JobType.SCAN_ROOT and root is not None:
        if body.root_offline:
            mark_root_offline(db, root)
        elif was_running and body.succeeded and job.started_at is not None:
            # Only a complete, uncancelled scan may conclude that unseen files are missing.
            outcome = finish_scan(db, root, job.started_at, now)
            result["missing"] = outcome.missing
            if outcome.excluded:
                result["excluded"] = outcome.excluded
            removed_assets = outcome.removed_asset_ids
            job.result = result
    if job.job_type == JobType.EXPORT_EDIT and was_running and body.succeeded:
        _record_export(db, job, result)
    db.commit()
    for asset_id in removed_assets:
        thumbs.delete(asset_id)
        previews.delete(asset_id)
    logger.info(
        "job.finished",
        extra={"job_id": str(job.id), "status": str(job.status), "result": job.result},
    )
    return JobOut.model_validate(job)
