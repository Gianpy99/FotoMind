"""Semantic search embeddings table (ADR-0006: portable bytea, no pgvector required).

Revision ID: 0006_semantic_search
Revises: 0005_preview_sha256
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_semantic_search"
down_revision: str | None = "0005_preview_sha256"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TZ = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "asset_embedding",
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("model_id", sa.String(120), nullable=False),
        sa.Column("dim", sa.Integer(), nullable=False),
        sa.Column("vector", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", TZ, server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["media_asset.id"],
            name=op.f("fk_asset_embedding_asset_id_media_asset"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("asset_id", "model_id", name=op.f("pk_asset_embedding")),
    )
    op.create_index("ix_asset_embedding_model", "asset_embedding", ["model_id"])


def downgrade() -> None:
    op.drop_index("ix_asset_embedding_model", table_name="asset_embedding")
    op.drop_table("asset_embedding")
