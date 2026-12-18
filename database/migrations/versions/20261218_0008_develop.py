"""Development history: edit sessions, steps and exports (EPIC 6, DEV-005/007).

Revision ID: 0008_develop
Revises: 0007_ai_captions
Create Date: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008_develop"
down_revision: str | None = "0007_ai_captions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TZ = sa.DateTime(timezone=True)
JSONB = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.create_table(
        "edit_session",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("parent_session_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("engine", sa.String(40), nullable=False),
        sa.Column("head_seq", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.String(200), nullable=True),
        sa.Column("preview_sha256", sa.String(64), nullable=True),
        sa.Column("preview_key", sa.String(64), nullable=True),
        sa.Column("preview_engine_version", sa.String(200), nullable=True),
        sa.Column("preview_rendered_at", TZ, nullable=True),
        sa.Column("created_at", TZ, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", TZ, server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["media_asset.id"],
            name=op.f("fk_edit_session_asset_id_media_asset"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["parent_session_id"],
            ["edit_session.id"],
            name=op.f("fk_edit_session_parent_session_id_edit_session"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_edit_session")),
    )
    op.create_index(op.f("ix_edit_session_asset_id"), "edit_session", ["asset_id"])

    op.create_table(
        "edit_step",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("settings", JSONB, nullable=False),
        sa.Column("label", sa.String(200), nullable=False),
        sa.Column("created_at", TZ, server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["edit_session.id"],
            name=op.f("fk_edit_step_session_id_edit_session"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_edit_step")),
        sa.UniqueConstraint("session_id", "seq", name=op.f("uq_edit_step_session_id")),
    )

    op.create_table(
        "edit_export",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=True),
        sa.Column("job_id", sa.Uuid(), nullable=True),
        sa.Column("step_seq", sa.Integer(), nullable=False),
        sa.Column("settings", JSONB, nullable=False),
        sa.Column("engine", sa.String(40), nullable=False),
        sa.Column("engine_version", sa.String(200), nullable=False),
        sa.Column("format", sa.String(10), nullable=False),
        sa.Column("bit_depth", sa.SmallInteger(), nullable=False),
        sa.Column("colour_space", sa.String(40), nullable=False),
        sa.Column("quality", sa.SmallInteger(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("host", sa.String(255), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("warnings", JSONB, nullable=False),
        sa.Column("created_by", sa.String(200), nullable=True),
        sa.Column("created_at", TZ, server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["media_asset.id"],
            name=op.f("fk_edit_export_asset_id_media_asset"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["edit_session.id"],
            name=op.f("fk_edit_export_session_id_edit_session"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"], ["job.id"], name=op.f("fk_edit_export_job_id_job"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_edit_export")),
    )
    op.create_index(op.f("ix_edit_export_asset_id"), "edit_export", ["asset_id"])
    op.create_index(op.f("ix_edit_export_session_id"), "edit_export", ["session_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_edit_export_session_id"), table_name="edit_export")
    op.drop_index(op.f("ix_edit_export_asset_id"), table_name="edit_export")
    op.drop_table("edit_export")
    op.drop_table("edit_step")
    op.drop_index(op.f("ix_edit_session_asset_id"), table_name="edit_session")
    op.drop_table("edit_session")
