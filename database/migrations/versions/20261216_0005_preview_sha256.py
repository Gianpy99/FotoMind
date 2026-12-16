"""Larger viewer previews: store preview_sha256 on media_asset.

Revision ID: 0005_preview_sha256
Revises: 0004_location_metadata
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_preview_sha256"
down_revision: str | None = "0004_location_metadata"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("media_asset", sa.Column("preview_sha256", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("media_asset", "preview_sha256")
