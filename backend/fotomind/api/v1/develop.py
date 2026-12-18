"""Develop (EPIC 6): non-destructive edit versions, previews and exports.

The Pi only stores recipes and small preview JPEGs; decoding RAW files and writing exports
happens on the worker that owns the original (ADR-0004, ADR-0007).
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Response, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from fotomind.api.auth import UserDep
from fotomind.api.deps import DbDep, EditPreviewsDep, EditThumbsDep
from fotomind.api.v1.schemas import JobOut
from fotomind.application import jobs as job_service
from fotomind.domain.enums import AssetType, Availability, MediaFileRole
from fotomind.infrastructure.db.models import (
    EditExport,
    EditSession,
    MediaAsset,
    MediaFile,
    StorageRoot,
)
from fotomind.modules.editing import history
from fotomind.modules.editing.settings import DevelopSettings, render_key
from fotomind.modules.imaging.engine import DEFAULT_ENGINE, ENGINES

router = APIRouter(tags=["develop"])

Name = Annotated[str, StringConstraints(min_length=1, max_length=120, strip_whitespace=True)]
EngineId = Literal["libraw", "rawtherapee"]
DEVELOPABLE_SUFFIXES = (
    ".cr2", ".cr3", ".arw", ".nef", ".dng", ".raf", ".orf", ".rw2",
    ".jpg", ".jpeg", ".png", ".tif", ".tiff",
)  # fmt: skip
PREVIEW_PX = 2048
AUTO_SESSION_NAME = "Auto"
MAX_AUTO_ASSETS = 10000


class EngineOut(BaseModel):
    id: str
    label: str
    lens_correction: bool
    description: str


class EditStepOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    seq: int
    label: str
    created_at: datetime


class EditSessionOut(BaseModel):
    id: uuid.UUID
    asset_id: uuid.UUID
    parent_session_id: uuid.UUID | None
    name: str
    engine: str
    head_seq: int
    can_undo: bool
    can_redo: bool
    settings: DevelopSettings
    steps: list[EditStepOut]
    render_key: str
    # Latest rendered preview; ``preview_current`` is False while a newer render is pending.
    preview_url: str | None
    preview_current: bool
    preview_engine_version: str | None
    created_by: str | None
    created_at: datetime
    updated_at: datetime


class SessionCreate(BaseModel):
    name: Name | None = None
    engine: EngineId = DEFAULT_ENGINE
    # Duplicate this version (its current settings) instead of starting from the original.
    from_session_id: uuid.UUID | None = None


class SessionUpdate(BaseModel):
    name: Name | None = None
    engine: EngineId | None = None


class StepCreate(BaseModel):
    settings: DevelopSettings
    label: Annotated[str, StringConstraints(max_length=200, strip_whitespace=True)] | None = None


class HeadUpdate(BaseModel):
    seq: int = Field(ge=0)


class PreviewRequest(BaseModel):
    max_px: int = Field(default=PREVIEW_PX, ge=256, le=4096)


class AutoSettingsQueued(BaseModel):
    # When it succeeds, ``job.result.settings`` holds the auto values to apply.
    job: JobOut


class PreviewQueued(BaseModel):
    session: EditSessionOut
    # None when the stored preview already matches the current settings.
    job: JobOut | None


class ExportCreate(BaseModel):
    session_id: uuid.UUID
    format: Literal["jpeg", "tiff"] = "jpeg"
    bit_depth: Literal[8, 16] = 8
    quality: int = Field(default=92, ge=50, le=100)
    # Long edge in pixels; None exports at full resolution.
    max_px: int | None = Field(default=None, ge=256, le=20000)

    @model_validator(mode="after")
    def _jpeg_is_8_bit(self) -> "ExportCreate":
        if self.format == "jpeg" and self.bit_depth != 8:
            raise ValueError("JPEG exports are 8-bit")
        return self


class AutoDevelopRequest(BaseModel):
    asset_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_AUTO_ASSETS)


class AutoDevelopQueued(BaseModel):
    # None when every photo was skipped.
    job: JobOut | None
    queued: int
    # Not photos, or already edited (auto develop never touches existing versions).
    skipped: int


class EditExportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    asset_id: uuid.UUID
    session_id: uuid.UUID | None
    job_id: uuid.UUID | None
    step_seq: int
    settings: DevelopSettings
    engine: str
    engine_version: str
    format: str
    bit_depth: int
    colour_space: str
    quality: int | None
    width: int
    height: int
    host: str
    path: str
    size_bytes: int
    sha256: str
    warnings: list[str]
    created_by: str | None
    created_at: datetime


def session_out(session: EditSession) -> EditSessionOut:
    settings = history.current_settings(session)
    key = render_key(settings, session.engine)
    preview_url = None
    if session.preview_sha256:
        preview_url = f"/api/v1/edit-sessions/{session.id}/preview?v={session.preview_sha256[:16]}"
    return EditSessionOut(
        id=session.id,
        asset_id=session.asset_id,
        parent_session_id=session.parent_session_id,
        name=session.name,
        engine=session.engine,
        head_seq=session.head_seq,
        can_undo=session.head_seq > 0,
        can_redo=session.head_seq < history.max_seq(session),
        settings=settings,
        steps=[EditStepOut.model_validate(s) for s in session.steps],
        render_key=key,
        preview_url=preview_url,
        preview_current=bool(session.preview_sha256) and session.preview_key == key,
        preview_engine_version=session.preview_engine_version,
        created_by=session.created_by,
        created_at=session.created_at,
        updated_at=session.updated_at,
    )


def _asset_or_404(db: Session, asset_id: uuid.UUID) -> MediaAsset:
    asset = db.get(MediaAsset, asset_id)
    if asset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Asset not found")
    return asset


def _session_or_404(db: Session, session_id: uuid.UUID) -> EditSession:
    session = db.get(EditSession, session_id)
    if session is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Edit version not found")
    return session


def _commit_out(db: Session, session: EditSession) -> EditSessionOut:
    session.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(session)
    return session_out(session)


def develop_source(db: Session, asset: MediaAsset) -> tuple[MediaFile, StorageRoot]:
    """The original to develop: the RAW when there is one, otherwise the image itself."""
    if asset.asset_type != AssetType.PHOTO:
        raise HTTPException(status.HTTP_409_CONFLICT, "Only photos can be developed")
    candidates = [
        f
        for f in asset.files
        if f.role in (MediaFileRole.RAW_ORIGINAL, MediaFileRole.ORIGINAL)
        and f.relative_path.lower().endswith(DEVELOPABLE_SUFFIXES)
    ]
    if not candidates:
        raise HTTPException(status.HTTP_409_CONFLICT, "This photo has no developable original")
    online = [
        f
        for f in candidates
        if f.availability == Availability.ONLINE
        and f.storage_root.availability == Availability.ONLINE
    ]
    if not online:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "The original is offline; connect its drive to develop it"
        )
    online.sort(key=lambda f: f.role != MediaFileRole.RAW_ORIGINAL)
    return online[0], online[0].storage_root


def _job_params(
    session: EditSession, file: MediaFile, settings: DevelopSettings
) -> dict[str, object]:
    return {
        "session_id": str(session.id),
        "asset_id": str(session.asset_id),
        "step_seq": session.head_seq,
        "relative_path": file.relative_path,
        "engine": session.engine,
        "settings": settings.canonical(),
        "render_key": render_key(settings, session.engine),
    }


def unedited_photos(db: Session, asset_ids: list[uuid.UUID]) -> list[uuid.UUID]:
    """The photos among ``asset_ids`` that have no edit version yet, in the given order."""
    has_edit = exists().where(EditSession.asset_id == MediaAsset.id)
    found: set[uuid.UUID] = set()
    for i in range(0, len(asset_ids), 1000):
        chunk = asset_ids[i : i + 1000]
        found.update(
            db.scalars(
                select(MediaAsset.id).where(
                    MediaAsset.id.in_(chunk), MediaAsset.asset_type == AssetType.PHOTO, ~has_edit
                )
            )
        )
    return [a for a in dict.fromkeys(asset_ids) if a in found]


@router.post("/develop/auto", response_model=AutoDevelopQueued)
def auto_develop(body: AutoDevelopRequest, db: DbDep, user: UserDep) -> AutoDevelopQueued:
    """Queue an automatic starting edit ("Auto" version + preview) for photos without edits."""
    todo = unedited_photos(db, body.asset_ids)
    skipped = len(set(body.asset_ids)) - len(todo)
    if not todo:
        return AutoDevelopQueued(job=None, queued=0, skipped=skipped)
    job = job_service.queue_auto_develop(db, todo, user.username)
    db.commit()
    return AutoDevelopQueued(job=JobOut.model_validate(job), queued=len(todo), skipped=skipped)


@router.post("/assets/{asset_id}/develop/auto-settings", response_model=AutoSettingsQueued)
def auto_settings_for(asset_id: uuid.UUID, db: DbDep, user: UserDep) -> AutoSettingsQueued:
    """Analyse one photo on the worker ("Auto" button); the UI applies the result as a step."""
    asset = _asset_or_404(db, asset_id)
    if asset.asset_type != AssetType.PHOTO:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Only photos can be developed")
    file, root = develop_source(db, asset)
    params = {"asset_id": str(asset.id), "relative_path": file.relative_path}
    job = job_service.queue_analyse(db, root, params, user.username)
    db.commit()
    return AutoSettingsQueued(job=JobOut.model_validate(job))


@router.get("/develop/engines", response_model=list[EngineOut])
def list_engines(_user: UserDep) -> list[EngineOut]:
    """Engines a worker may offer; availability is checked when a job runs on the PC."""
    return [EngineOut(**vars(info)) for info in ENGINES.values()]


@router.get("/assets/{asset_id}/edit-sessions", response_model=list[EditSessionOut])
def list_sessions(asset_id: uuid.UUID, db: DbDep, _user: UserDep) -> list[EditSessionOut]:
    _asset_or_404(db, asset_id)
    sessions = db.scalars(
        select(EditSession)
        .where(EditSession.asset_id == asset_id)
        .order_by(EditSession.created_at, EditSession.name)
    )
    return [session_out(s) for s in sessions]


@router.post(
    "/assets/{asset_id}/edit-sessions",
    response_model=EditSessionOut,
    status_code=status.HTTP_201_CREATED,
)
def create_session(
    asset_id: uuid.UUID, body: SessionCreate, db: DbDep, user: UserDep
) -> EditSessionOut:
    asset = _asset_or_404(db, asset_id)
    develop_source(db, asset)
    if body.from_session_id is not None:
        source = _session_or_404(db, body.from_session_id)
        if source.asset_id != asset.id:
            raise HTTPException(status.HTTP_409_CONFLICT, "That version belongs to another photo")
        session = history.duplicate_session(db, source, asset, created_by=user.username)
        if body.name:
            session.name = body.name
    else:
        session = history.create_session(
            db, asset, name=body.name, engine=body.engine, created_by=user.username
        )
    return _commit_out(db, session)


@router.get("/edit-sessions/{session_id}", response_model=EditSessionOut)
def get_session(session_id: uuid.UUID, db: DbDep, _user: UserDep) -> EditSessionOut:
    return session_out(_session_or_404(db, session_id))


@router.patch("/edit-sessions/{session_id}", response_model=EditSessionOut)
def update_session(
    session_id: uuid.UUID, body: SessionUpdate, db: DbDep, _user: UserDep
) -> EditSessionOut:
    session = _session_or_404(db, session_id)
    if body.name is not None:
        session.name = body.name
    if body.engine is not None:
        session.engine = body.engine
    return _commit_out(db, session)


@router.delete("/edit-sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_session(
    session_id: uuid.UUID,
    db: DbDep,
    previews: EditPreviewsDep,
    thumbs: EditThumbsDep,
    _user: UserDep,
) -> Response:
    """Removes the version and its history; exported files on the PC are kept."""
    session = _session_or_404(db, session_id)
    db.delete(session)
    db.commit()
    previews.delete(session_id)
    thumbs.delete(session_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/edit-sessions/{session_id}/steps", response_model=EditSessionOut)
def add_step(session_id: uuid.UUID, body: StepCreate, db: DbDep, _user: UserDep) -> EditSessionOut:
    session = _session_or_404(db, session_id)
    try:
        history.add_step(db, session, body.settings, body.label)
    except ValueError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return _commit_out(db, session)


@router.post("/edit-sessions/{session_id}/undo", response_model=EditSessionOut)
def undo(session_id: uuid.UUID, db: DbDep, _user: UserDep) -> EditSessionOut:
    session = _session_or_404(db, session_id)
    history.undo(session)
    return _commit_out(db, session)


@router.post("/edit-sessions/{session_id}/redo", response_model=EditSessionOut)
def redo(session_id: uuid.UUID, db: DbDep, _user: UserDep) -> EditSessionOut:
    session = _session_or_404(db, session_id)
    history.redo(session)
    return _commit_out(db, session)


@router.post("/edit-sessions/{session_id}/reset", response_model=EditSessionOut)
def reset(session_id: uuid.UUID, db: DbDep, _user: UserDep) -> EditSessionOut:
    session = _session_or_404(db, session_id)
    history.reset(db, session)
    return _commit_out(db, session)


@router.post("/edit-sessions/{session_id}/head", response_model=EditSessionOut)
def set_head(session_id: uuid.UUID, body: HeadUpdate, db: DbDep, _user: UserDep) -> EditSessionOut:
    """Jump to a history step (like clicking an entry in the History panel)."""
    session = _session_or_404(db, session_id)
    try:
        history.set_head(session, body.seq)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return _commit_out(db, session)


@router.post("/edit-sessions/{session_id}/preview", response_model=PreviewQueued)
def request_preview(
    session_id: uuid.UUID, body: PreviewRequest, db: DbDep, user: UserDep
) -> PreviewQueued:
    """Queue a render of the current settings on the worker that owns the original."""
    session = _session_or_404(db, session_id)
    out = session_out(session)
    if out.preview_current:
        return PreviewQueued(session=out, job=None)
    file, root = develop_source(db, _asset_or_404(db, session.asset_id))
    params = _job_params(session, file, out.settings) | {"max_px": body.max_px}
    job = job_service.queue_render(db, root, params, user.username, datetime.now(UTC))
    db.commit()
    return PreviewQueued(session=out, job=JobOut.model_validate(job))


@router.get(
    "/edit-sessions/{session_id}/preview",
    response_class=FileResponse,
    responses={200: {"content": {"image/jpeg": {}}}, 404: {"description": "No preview"}},
)
def get_preview(
    session_id: uuid.UUID, db: DbDep, previews: EditPreviewsDep, _user: UserDep
) -> FileResponse:
    sha = db.scalar(select(EditSession.preview_sha256).where(EditSession.id == session_id))
    path = previews.path_for(session_id)
    if not sha or not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Preview not available")
    return FileResponse(
        path,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=31536000, immutable", "ETag": f'"{sha}"'},
    )


@router.get(
    "/edit-sessions/{session_id}/thumbnail",
    response_class=FileResponse,
    responses={200: {"content": {"image/jpeg": {}}}, 404: {"description": "No thumbnail"}},
)
def get_thumbnail(
    session_id: uuid.UUID, db: DbDep, thumbs: EditThumbsDep, _user: UserDep
) -> FileResponse:
    sha = db.scalar(select(EditSession.thumbnail_sha256).where(EditSession.id == session_id))
    path = thumbs.path_for(session_id)
    if not sha or not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Thumbnail not available")
    return FileResponse(
        path,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=31536000, immutable", "ETag": f'"{sha}"'},
    )


@router.post("/exports", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def create_export(body: ExportCreate, db: DbDep, user: UserDep) -> JobOut:
    """Queue a JPEG/TIFF export of a version's current settings; the file is written on the
    worker PC (FOTOMIND_EXPORT_DIR), never next to the original."""
    session = _session_or_404(db, body.session_id)
    file, root = develop_source(db, _asset_or_404(db, session.asset_id))
    settings = history.current_settings(session)
    params = _job_params(session, file, settings) | {
        "session_name": session.name,
        "format": body.format,
        "bit_depth": body.bit_depth,
        "quality": body.quality,
        "max_px": body.max_px,
    }
    job = job_service.queue_export(db, root, params, user.username)
    db.commit()
    return JobOut.model_validate(job)


@router.get("/exports", response_model=list[EditExportOut])
def list_exports(
    db: DbDep,
    _user: UserDep,
    asset_id: uuid.UUID | None = None,
    session_id: uuid.UUID | None = None,
    limit: int = 50,
) -> list[EditExportOut]:
    query = select(EditExport).order_by(EditExport.created_at.desc())
    if asset_id is not None:
        query = query.where(EditExport.asset_id == asset_id)
    if session_id is not None:
        query = query.where(EditExport.session_id == session_id)
    rows = db.scalars(query.limit(max(1, min(limit, 200))))
    return [EditExportOut.model_validate(r) for r in rows]
