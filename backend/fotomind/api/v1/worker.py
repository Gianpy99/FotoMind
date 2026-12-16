"""Endpoints for the PC worker (portal auth + X-FotoMind-Worker-Token).

The worker sends metadata and small JPEG thumbnails only; originals never leave the PC.
"""

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import exists, select

from fotomind.api.deps import DbDep, PreviewsDep, SettingsDep, ThumbsDep, WorkerDep
from fotomind.api.v1.schemas import JobOut, StorageRootOut, thumbnail_url
from fotomind.api.v1.storage import roots_with_counts
from fotomind.application import jobs as job_service
from fotomind.domain.enums import JobStatus, JobType
from fotomind.infrastructure.db.models import (
    AssetEmbedding,
    Job,
    MediaAsset,
    MediaFile,
    StorageRoot,
)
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
    _worker: WorkerDep,
) -> IngestResult:
    root = _root_or_404(db, root_id)
    result = ingest_batch(db, root, body, datetime.now(UTC))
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
    job = job_service.claim_next(
        db,
        host=body.host,
        worker_id=body.worker_id,
        now=datetime.now(UTC),
        stale_after=timedelta(seconds=settings.job_stale_after_s),
        job_types=body.job_types,
    )
    if job is None:
        db.rollback()
        return Response(status_code=status.HTTP_204_NO_CONTENT)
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
    db.commit()
    for asset_id in removed_assets:
        thumbs.delete(asset_id)
        previews.delete(asset_id)
    logger.info(
        "job.finished",
        extra={"job_id": str(job.id), "status": str(job.status), "result": job.result},
    )
    return JobOut.model_validate(job)
