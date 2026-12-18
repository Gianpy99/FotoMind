"""Library tiles for developed versions: store thumbnail_sha256 on edit_session.

Revision ID: 0009_edit_thumbnail
Revises: 0008_develop
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009_edit_thumbnail"
down_revision: str | None = "0008_develop"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("edit_session", sa.Column("thumbnail_sha256", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("edit_session", "thumbnail_sha256")
