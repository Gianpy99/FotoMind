"""Non-destructive edit history (DEV-005): versions, steps, undo/redo, reset, duplicate.

Each step stores the complete recipe, so any step can be rendered on its own and history
never needs replaying. ``head_seq`` is the current step (0 = the original).
"""

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from fotomind.infrastructure.db.models import EditSession, EditStep, MediaAsset
from fotomind.modules.editing.settings import (
    ORIGINAL,
    DevelopSettings,
    describe_change,
    parse_settings,
)
from fotomind.modules.imaging.engine import DEFAULT_ENGINE

MAX_STEPS = 500


def _step(session: EditSession, seq: int) -> EditStep | None:
    return next((s for s in session.steps if s.seq == seq), None)


def current_settings(session: EditSession) -> DevelopSettings:
    step = _step(session, session.head_seq) if session.head_seq else None
    return parse_settings(step.settings) if step else ORIGINAL


def max_seq(session: EditSession) -> int:
    return max((s.seq for s in session.steps), default=0)


def _next_name(db: Session, asset_id: uuid.UUID) -> str:
    count = db.scalar(select(func.count()).where(EditSession.asset_id == asset_id)) or 0
    return f"Version {count + 1}"


def create_session(
    db: Session,
    asset: MediaAsset,
    *,
    name: str | None = None,
    engine: str = DEFAULT_ENGINE,
    settings: DevelopSettings | None = None,
    parent: EditSession | None = None,
    created_by: str | None = None,
    label: str | None = None,
) -> EditSession:
    session = EditSession(
        asset_id=asset.id,
        parent_session_id=parent.id if parent else None,
        name=name or _next_name(db, asset.id),
        engine=engine,
        head_seq=0,
        created_by=created_by,
    )
    db.add(session)
    db.flush()
    if settings is not None and not settings.is_original():
        if label is None:
            label = f"Copied from {parent.name}" if parent else describe_change(ORIGINAL, settings)
        _append(db, session, settings, label)
    return session


def duplicate_session(
    db: Session, source: EditSession, asset: MediaAsset, *, created_by: str | None = None
) -> EditSession:
    return create_session(
        db,
        asset,
        name=f"{source.name} copy",
        engine=source.engine,
        settings=current_settings(source),
        parent=source,
        created_by=created_by,
    )


def _append(db: Session, session: EditSession, settings: DevelopSettings, label: str) -> None:
    # A new edit after an undo discards the redo branch.
    redo = [s for s in session.steps if s.seq > session.head_seq]
    if redo:
        for s in redo:
            session.steps.remove(s)
        # Delete before inserting the replacement step: (session_id, seq) is unique.
        db.flush()
    seq = session.head_seq + 1
    if seq > MAX_STEPS:
        raise ValueError(f"history is limited to {MAX_STEPS} steps; duplicate the version")
    step = EditStep(session_id=session.id, seq=seq, settings=settings.canonical(), label=label)
    session.steps.append(step)
    session.head_seq = seq
    db.flush()


def add_step(
    db: Session, session: EditSession, settings: DevelopSettings, label: str | None = None
) -> bool:
    """Record ``settings`` as the new current state. Returns False when nothing changed."""
    before = current_settings(session)
    if settings.canonical() == before.canonical():
        return False
    _append(db, session, settings, label or describe_change(before, settings))
    return True


def reset(db: Session, session: EditSession) -> bool:
    """Back to the original as a new (undoable) step."""
    return add_step(db, session, ORIGINAL, "Reset to original")


def set_head(session: EditSession, seq: int) -> None:
    if seq < 0 or seq > max_seq(session):
        raise ValueError(f"step {seq} does not exist")
    session.head_seq = seq


def undo(session: EditSession) -> bool:
    if session.head_seq == 0:
        return False
    session.head_seq -= 1
    return True


def redo(session: EditSession) -> bool:
    if session.head_seq >= max_seq(session):
        return False
    session.head_seq += 1
    return True
