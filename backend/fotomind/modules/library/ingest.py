"""Catalogue ingest: turns worker scan reports into media_asset / media_file rows.

Identity rules (ADR-0002):
- a file is identified by (storage_root, relative_path);
- an asset is identified by content: a new path whose SHA-256 matches an existing original is
  attached to that asset (duplicate or moved file) instead of creating a new asset;
- files not seen by a completed scan become ``missing``; an unreachable root makes its files
  ``offline`` (never deleted);
- unseen files matching the root's exclusion patterns leave the catalogue (LIB-003).
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from pydantic import BaseModel, Field, StringConstraints, field_validator
from sqlalchemy import delete, exists, select, update
from sqlalchemy.orm import Session

from fotomind.domain.enums import AssetType, Availability, MediaFileRole
from fotomind.infrastructure.db.models import MediaAsset, MediaFile, StorageRoot
from fotomind.modules.metadata.edits import FileValues, apply_file_values
from fotomind.modules.storage.paths import is_excluded, normalise_relative_path

Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
ShortText = Annotated[str, StringConstraints(max_length=200)]
MetadataValue = str | int | float | bool | None

INGESTABLE_ROLES = {MediaFileRole.ORIGINAL, MediaFileRole.RAW_ORIGINAL}


class FileReport(BaseModel):
    """What the worker learned about one original file (no pixels, metadata only)."""

    relative_path: str
    size_bytes: int = Field(ge=0)
    mtime: datetime
    sha256: Sha256
    mime_type: Annotated[str, StringConstraints(max_length=100)]
    asset_type: AssetType
    role: MediaFileRole = MediaFileRole.ORIGINAL
    captured_at: datetime | None = None
    width: int | None = Field(default=None, gt=0)
    height: int | None = Field(default=None, gt=0)
    duration_s: float | None = Field(default=None, ge=0)
    camera_make: ShortText | None = None
    camera_model: ShortText | None = None
    lens_model: ShortText | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    # Workers re-read originals whose catalogue entry came from an older extractor.
    extractor_version: int = Field(default=1, ge=0)
    metadata: dict[str, MetadataValue] = Field(default_factory=dict, max_length=64)

    @field_validator("relative_path")
    @classmethod
    def _safe_path(cls, value: str) -> str:
        return normalise_relative_path(value)

    @field_validator("mtime", "captured_at")
    @classmethod
    def _utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

    @field_validator("role")
    @classmethod
    def _original_roles_only(cls, value: MediaFileRole) -> MediaFileRole:
        if value not in INGESTABLE_ROLES:
            raise ValueError("only original files can be reported by a scan")
        return value


class IngestBatch(BaseModel):
    files: list[FileReport] = Field(default_factory=list, max_length=500)
    # Relative paths whose size and mtime did not change since the previous scan.
    unchanged: list[str] = Field(default_factory=list, max_length=5000)

    @field_validator("unchanged")
    @classmethod
    def _safe_paths(cls, values: list[str]) -> list[str]:
        return [normalise_relative_path(v) for v in values]


class IngestedFile(BaseModel):
    relative_path: str
    asset_id: uuid.UUID
    needs_thumbnail: bool
    needs_preview: bool = False


class IngestResult(BaseModel):
    files: list[IngestedFile]
    unchanged_seen: int
    # Assets left without files (content changed); their thumbnails should be removed.
    orphaned_asset_ids: list[uuid.UUID]
    # Assets this batch created (new content), e.g. for auto develop on import.
    new_asset_ids: list[uuid.UUID] = []


def _apply_report(asset: MediaAsset, report: FileReport, display_name: str) -> None:
    asset.asset_type = report.asset_type
    asset.display_name = display_name[:500]
    asset.width = report.width
    asset.height = report.height
    asset.duration_s = report.duration_s
    asset.metadata_ = dict(report.metadata)
    asset.extractor_version = report.extractor_version
    apply_file_values(
        asset,
        FileValues(
            captured_at=report.captured_at,
            sort_at=report.captured_at or report.mtime,
            latitude=report.latitude,
            longitude=report.longitude,
            camera_make=report.camera_make,
            camera_model=report.camera_model,
            lens_model=report.lens_model,
        ),
    )


def _asset_with_content(session: Session, sha256: str) -> MediaAsset | None:
    return session.scalar(
        select(MediaAsset)
        .join(MediaFile, MediaFile.asset_id == MediaAsset.id)
        .where(MediaFile.sha256 == sha256, MediaFile.role.in_(INGESTABLE_ROLES))
        .limit(1)
    )


def _split_dir_stem(relative_path: str) -> tuple[str, str]:
    folder, _, filename = relative_path.rpartition("/")
    stem = filename.rsplit(".", 1)[0] if "." in filename else filename
    return folder, stem.casefold()


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _pair_candidate(session: Session, root_id: uuid.UUID, report: FileReport) -> MediaAsset | None:
    """Find a same-folder, same-stem RAW+JPEG companion under the same root (PRD 3.7)."""
    if report.asset_type != AssetType.PHOTO:
        return None
    if report.role == MediaFileRole.RAW_ORIGINAL:
        role_filter = (
            MediaFile.role == MediaFileRole.ORIGINAL,
            MediaFile.mime_type == "image/jpeg",
        )
    elif report.role == MediaFileRole.ORIGINAL and report.mime_type == "image/jpeg":
        role_filter = (MediaFile.role == MediaFileRole.RAW_ORIGINAL,)
    else:
        return None

    folder, stem = _split_dir_stem(report.relative_path)
    if not stem:
        return None
    prefix = (
        f"{_escape_like(folder)}/{_escape_like(stem)}.%" if folder else f"{_escape_like(stem)}.%"
    )
    stmt = select(MediaFile).where(
        MediaFile.storage_root_id == root_id,
        MediaFile.relative_path.ilike(prefix, escape="\\"),
        *role_filter,
    )
    if not folder:
        stmt = stmt.where(~MediaFile.relative_path.contains("/"))

    for candidate in session.scalars(stmt):
        if _split_dir_stem(candidate.relative_path) != (folder, stem):
            continue
        asset = candidate.asset
        if asset.asset_type != AssetType.PHOTO:
            continue
        if any(existing.role == report.role for existing in asset.files):
            continue
        if asset.captured_at is not None and report.captured_at is not None:
            delta = abs((_as_utc(asset.captured_at) - _as_utc(report.captured_at)).total_seconds())
            if delta > 86_400:
                continue
        return asset
    return None


def ingest_batch(
    session: Session, root: StorageRoot, batch: IngestBatch, now: datetime
) -> IngestResult:
    results: list[IngestedFile] = []
    touched_assets: set[uuid.UUID] = set()
    previous_assets: set[uuid.UUID] = set()

    created: list[uuid.UUID] = []
    for report in batch.files:
        display_name = report.relative_path.rsplit("/", 1)[-1]
        file = session.scalar(
            select(MediaFile).where(
                MediaFile.storage_root_id == root.id,
                MediaFile.relative_path == report.relative_path,
            )
        )
        if file is not None and file.sha256 != report.sha256:
            # Content changed in place: the file belongs to whichever asset has the new content.
            previous_assets.add(file.asset_id)
            asset = _asset_with_content(session, report.sha256) or _pair_candidate(
                session, root.id, report
            )
            if asset is None:
                asset = MediaAsset(rating=0, availability=Availability.ONLINE, metadata_={})
                _apply_report(asset, report, display_name)
                session.add(asset)
                session.flush()
                created.append(asset.id)
            file.asset = asset
            file.sha256 = report.sha256
        elif file is None:
            asset = _asset_with_content(session, report.sha256) or _pair_candidate(
                session, root.id, report
            )
            if asset is None:
                asset = MediaAsset(rating=0, availability=Availability.ONLINE, metadata_={})
                _apply_report(asset, report, display_name)
                session.add(asset)
                session.flush()
                created.append(asset.id)
            file = MediaFile(
                asset=asset,
                storage_root_id=root.id,
                relative_path=report.relative_path,
                sha256=report.sha256,
            )
            session.add(file)
        else:
            asset = file.asset
            # Same content, re-extracted metadata (e.g. a better extractor). Duplicates keep the
            # metadata of the copy that created the asset.
            if len(asset.files) == 1:
                _apply_report(asset, report, display_name)
            else:
                # Still record the extractor so the duplicate is not re-read on every scan.
                asset.extractor_version = max(
                    asset.extractor_version or 0, report.extractor_version
                )

        file.role = report.role
        file.mime_type = report.mime_type
        file.size_bytes = report.size_bytes
        file.mtime = report.mtime
        file.availability = Availability.ONLINE
        file.last_seen_at = now
        session.flush()
        touched_assets.add(asset.id)
        results.append(
            IngestedFile(
                relative_path=report.relative_path,
                asset_id=asset.id,
                needs_thumbnail=asset.thumbnail_sha256 is None,
                needs_preview=asset.preview_sha256 is None,
            )
        )

    unchanged_seen = 0
    if batch.unchanged:
        unchanged_seen = session.execute(
            update(MediaFile)
            .where(
                MediaFile.storage_root_id == root.id,
                MediaFile.relative_path.in_(batch.unchanged),
            )
            .values(last_seen_at=now, availability=Availability.ONLINE)
            .execution_options(synchronize_session=False)
        ).rowcount

    orphaned: list[uuid.UUID] = []
    for asset_id in previous_assets - touched_assets:
        asset = session.get(MediaAsset, asset_id)
        if asset is not None:
            session.refresh(asset, ["files"])
            if not asset.files:
                session.delete(asset)
                orphaned.append(asset_id)
    session.flush()
    return IngestResult(
        files=results,
        unchanged_seen=unchanged_seen,
        orphaned_asset_ids=orphaned,
        new_asset_ids=[a for a in created if a not in set(orphaned)],
    )


def recompute_asset_availability(session: Session, root_id: uuid.UUID) -> None:
    """An asset is online if any file is online, offline if any root holding it is offline."""
    in_root = select(MediaFile.asset_id).where(MediaFile.storage_root_id == root_id)

    def has_file(state: Availability) -> Any:
        return exists().where(MediaFile.asset_id == MediaAsset.id, MediaFile.availability == state)

    for state, condition in (
        (Availability.ONLINE, has_file(Availability.ONLINE)),
        (Availability.OFFLINE, ~has_file(Availability.ONLINE) & has_file(Availability.OFFLINE)),
        (
            Availability.MISSING,
            ~has_file(Availability.ONLINE) & ~has_file(Availability.OFFLINE),
        ),
    ):
        session.execute(
            update(MediaAsset)
            .where(MediaAsset.id.in_(in_root), condition, MediaAsset.availability != state)
            .values(availability=state)
            .execution_options(synchronize_session=False)
        )


class ScanOutcome(BaseModel):
    missing: int
    excluded: int
    # Assets whose only files were excluded; they left the catalogue (remove their thumbnails).
    removed_asset_ids: list[uuid.UUID]


def _drop_excluded(session: Session, root: StorageRoot, scan_started_at: datetime) -> ScanOutcome:
    """Unseen files matching the root's exclusions leave the catalogue instead of going missing."""
    patterns = list(root.exclude_patterns or [])
    if not patterns:
        return ScanOutcome(missing=0, excluded=0, removed_asset_ids=[])
    unseen = session.execute(
        select(MediaFile.id, MediaFile.asset_id, MediaFile.relative_path).where(
            MediaFile.storage_root_id == root.id, MediaFile.last_seen_at < scan_started_at
        )
    ).all()
    excluded = [(fid, aid) for fid, aid, path in unseen if is_excluded(path, patterns)]
    if not excluded:
        return ScanOutcome(missing=0, excluded=0, removed_asset_ids=[])
    for chunk in range(0, len(excluded), 500):
        ids = [fid for fid, _ in excluded[chunk : chunk + 500]]
        session.execute(
            delete(MediaFile)
            .where(MediaFile.id.in_(ids))
            .execution_options(synchronize_session=False)
        )
    removed: list[uuid.UUID] = []
    for asset_id in {aid for _, aid in excluded}:
        has_files = session.scalar(select(exists().where(MediaFile.asset_id == asset_id)))
        if not has_files:
            session.execute(delete(MediaAsset).where(MediaAsset.id == asset_id))
            removed.append(asset_id)
    session.expire_all()
    return ScanOutcome(missing=0, excluded=len(excluded), removed_asset_ids=removed)


def finish_scan(
    session: Session, root: StorageRoot, scan_started_at: datetime, now: datetime
) -> ScanOutcome:
    """Settle a complete scan: excluded unseen files are dropped, other unseen files go missing."""
    outcome = _drop_excluded(session, root, scan_started_at)
    missing = session.execute(
        update(MediaFile)
        .where(
            MediaFile.storage_root_id == root.id,
            MediaFile.last_seen_at < scan_started_at,
            MediaFile.availability != Availability.MISSING,
        )
        .values(availability=Availability.MISSING)
        .execution_options(synchronize_session=False)
    ).rowcount
    root.availability = Availability.ONLINE
    root.last_scan_at = now
    recompute_asset_availability(session, root.id)
    outcome.missing = missing
    return outcome


def mark_root_offline(session: Session, root: StorageRoot) -> None:
    """The root's disk/folder is unreachable: files are offline, not missing (LIB-009)."""
    root.availability = Availability.OFFLINE
    session.execute(
        update(MediaFile)
        .where(
            MediaFile.storage_root_id == root.id,
            MediaFile.availability == Availability.ONLINE,
        )
        .values(availability=Availability.OFFLINE)
        .execution_options(synchronize_session=False)
    )
    recompute_asset_availability(session, root.id)
