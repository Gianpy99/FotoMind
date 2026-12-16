"""AI auto-captioning columns and trigram index on media_asset (ADR-0005).

Revision ID: 0007_ai_captions
Revises: 0006_semantic_search
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007_ai_captions"
down_revision: str | None = "0006_semantic_search"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("media_asset", sa.Column("ai_caption", sa.Text(), nullable=True))
    op.add_column("media_asset", sa.Column("ai_caption_model", sa.String(120), nullable=True))
    op.create_index(
        "ix_media_asset_ai_caption_trgm",
        "media_asset",
        ["ai_caption"],
        postgresql_using="gin",
        postgresql_ops={"ai_caption": "gin_trgm_ops"},
    )


def downgrade() -> None:
    op.drop_index("ix_media_asset_ai_caption_trgm", table_name="media_asset")
    op.drop_column("media_asset", "ai_caption_model")
    op.drop_column("media_asset", "ai_caption")
