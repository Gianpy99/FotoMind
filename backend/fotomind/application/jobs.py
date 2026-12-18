"""Job queue backed by PostgreSQL (ADR-0001): the Pi stores jobs, PC workers claim and run them."""

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import case, or_, select
from sqlalchemy.orm import Session

from fotomind.domain.enums import JobStatus, JobType
from fotomind.infrastructure.db.models import Job, StorageRoot

ACTIVE = (JobStatus.QUEUED, JobStatus.RUNNING)


class JobConflictError(Exception):
    """The job is not (or no longer) owned by the calling worker."""


def queue_scan(session: Session, root: StorageRoot, requested_by: str | None) -> Job:
    """Queue a scan of ``root`` unless one is already queued or running (idempotent)."""
    existing = session.scalar(
        select(Job)
        .where(
            Job.storage_root_id == root.id,
            Job.job_type == JobType.SCAN_ROOT,
            Job.status.in_(ACTIVE),
        )
        .order_by(Job.created_at)
        .limit(1)
    )
    if existing is not None:
        return existing
    job = Job(
        job_type=JobType.SCAN_ROOT,
        status=JobStatus.QUEUED,
        host=root.host,
        storage_root_id=root.id,
        params={},
        result={},
        progress_done=0,
        attempts=0,
        requested_by=requested_by,
    )
    session.add(job)
    session.flush()
    return job


def queue_embed(session: Session, model_id: str, force: bool, requested_by: str | None) -> Job:
    """Queue a semantic-embedding job unless one is already queued or running."""
    existing = session.scalar(
        select(Job)
        .where(Job.job_type == JobType.EMBED_LIBRARY, Job.status.in_(ACTIVE))
        .order_by(Job.created_at)
        .limit(1)
    )
    if existing is not None:
        return existing
    job = Job(
        job_type=JobType.EMBED_LIBRARY,
        status=JobStatus.QUEUED,
        host=None,
        storage_root_id=None,
        params={"model_id": model_id, "force": force},
        result={},
        progress_done=0,
        attempts=0,
        requested_by=requested_by,
    )
    session.add(job)
    session.flush()
    return job


def queue_caption(session: Session, force: bool, requested_by: str | None) -> Job:
    """Queue an AI auto-captioning job unless one is already queued or running."""
    existing = session.scalar(
        select(Job)
        .where(Job.job_type == JobType.CAPTION_LIBRARY, Job.status.in_(ACTIVE))
        .order_by(Job.created_at)
        .limit(1)
    )
    if existing is not None:
        return existing
    job = Job(
        job_type=JobType.CAPTION_LIBRARY,
        status=JobStatus.QUEUED,
        host=None,
        storage_root_id=None,
        params={"force": force},
        result={},
        progress_done=0,
        attempts=0,
        requested_by=requested_by,
    )
    session.add(job)
    session.flush()
    return job


def _job(
    job_type: JobType,
    host: str | None,
    root_id: uuid.UUID | None,
    params: dict[str, Any],
    requested_by: str | None,
) -> Job:
    return Job(
        job_type=job_type,
        status=JobStatus.QUEUED,
        host=host,
        storage_root_id=root_id,
        params=params,
        result={},
        progress_done=0,
        attempts=0,
        requested_by=requested_by,
    )


def _active_for_session(session: Session, job_type: JobType, session_id: str) -> list[Job]:
    # Few develop jobs are ever active, so filter params in Python (portable across DBs).
    jobs = session.scalars(
        select(Job).where(Job.job_type == job_type, Job.status.in_(ACTIVE)).order_by(Job.created_at)
    )
    return [j for j in jobs if j.params.get("session_id") == session_id]


def queue_render(
    session: Session,
    root: StorageRoot,
    params: dict[str, Any],
    requested_by: str | None,
    now: datetime,
) -> Job:
    """Queue a develop preview. A newer request supersedes still-queued older ones."""
    active = _active_for_session(session, JobType.RENDER_EDIT, params["session_id"])
    for job in active:
        if job.params.get("render_key") == params["render_key"]:
            return job
    for job in active:
        if job.status == JobStatus.QUEUED:
            cancel(job, now)
    job = _job(JobType.RENDER_EDIT, root.host, root.id, params, requested_by)
    session.add(job)
    session.flush()
    return job


def queue_analyse(
    session: Session, root: StorageRoot, params: dict[str, Any], requested_by: str | None
) -> Job:
    """Queue an "Auto" analysis of one photo; reuses one already waiting for the same asset."""
    for job in session.scalars(
        select(Job).where(
            Job.job_type == JobType.ANALYSE_EDIT,
            Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
        )
    ):
        if job.params.get("asset_id") == params["asset_id"]:
            return job
    job = _job(JobType.ANALYSE_EDIT, root.host, root.id, params, requested_by)
    session.add(job)
    session.flush()
    return job


def queue_export(
    session: Session, root: StorageRoot, params: dict[str, Any], requested_by: str | None
) -> Job:
    job = _job(JobType.EXPORT_EDIT, root.host, root.id, params, requested_by)
    session.add(job)
    session.flush()
    return job


def queue_auto_develop(
    session: Session,
    asset_ids: list[uuid.UUID],
    requested_by: str | None,
    *,
    on_import: bool = False,
) -> Job:
    """Queue auto develop for ``asset_ids``. Import batches extend a still-queued import job,
    so one scan yields one job instead of one per ingest batch."""
    ids = [str(a) for a in asset_ids]
    if on_import:
        queued = session.scalars(
            select(Job).where(Job.job_type == JobType.AUTO_DEVELOP, Job.status == JobStatus.QUEUED)
        )
        for job in queued:
            if job.params.get("on_import"):
                known = set(job.params["asset_ids"])
                job.params = {
                    **job.params,
                    "asset_ids": job.params["asset_ids"] + [a for a in ids if a not in known],
                }
                session.flush()
                return job
    params: dict[str, Any] = {"asset_ids": ids, "on_import": on_import}
    job = _job(JobType.AUTO_DEVELOP, None, None, params, requested_by)
    session.add(job)
    session.flush()
    return job


def claim_next(
    session: Session,
    host: str,
    worker_id: str,
    now: datetime,
    stale_after: timedelta,
    job_types: list[str] | None = None,
) -> Job | None:
    """Atomically hand the oldest runnable job for ``host`` (or any host) to ``worker_id``.

    Running jobs whose heartbeat is older than ``stale_after`` are re-claimed, so a crashed or
    rebooted PC resumes its work (scans and embedding jobs are idempotent). Develop previews
    jump the queue because someone is waiting for them.
    """
    interactive = case((Job.job_type.in_([JobType.RENDER_EDIT, JobType.ANALYSE_EDIT]), 0), else_=1)
    query = (
        select(Job)
        .where(
            or_(Job.host == host, Job.host.is_(None)),
            or_(
                Job.status == JobStatus.QUEUED,
                (Job.status == JobStatus.RUNNING) & (Job.heartbeat_at < now - stale_after),
            ),
        )
        .order_by(interactive, Job.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job_types:
        query = query.where(Job.job_type.in_(job_types))
    job = session.scalar(query)
    if job is None:
        return None
    job.status = JobStatus.RUNNING
    job.worker_id = worker_id
    job.attempts += 1
    job.started_at = now
    job.heartbeat_at = now
    job.progress_done = 0
    job.progress_total = None
    job.message = None
    job.error = None
    session.flush()
    return job


def _owned(job: Job, worker_id: str) -> None:
    if job.worker_id != worker_id or job.status not in (JobStatus.RUNNING, JobStatus.CANCELLED):
        raise JobConflictError("job is not running for this worker")


def report_progress(
    job: Job, worker_id: str, done: int, total: int | None, message: str | None, now: datetime
) -> bool:
    """Record a heartbeat. Returns True when the job was cancelled and the worker should stop."""
    _owned(job, worker_id)
    if job.status == JobStatus.CANCELLED:
        return True
    job.progress_done = done
    job.progress_total = total
    job.message = message
    job.heartbeat_at = now
    return False


def complete(
    job: Job,
    worker_id: str,
    succeeded: bool,
    error: str | None,
    result: dict[str, Any],
    now: datetime,
) -> None:
    _owned(job, worker_id)
    if job.status == JobStatus.RUNNING:
        job.status = JobStatus.SUCCEEDED if succeeded else JobStatus.FAILED
    job.error = None if succeeded else (error or "failed")[:4000]
    job.result = result
    job.heartbeat_at = now
    job.finished_at = now


def cancel(job: Job, now: datetime) -> None:
    if job.status in ACTIVE:
        job.status = JobStatus.CANCELLED
        job.finished_at = now


def get_job(session: Session, job_id: uuid.UUID) -> Job | None:
    return session.get(Job, job_id)
