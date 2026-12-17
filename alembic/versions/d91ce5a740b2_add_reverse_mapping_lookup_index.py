"""add functional index for reverse mapping lookups

Revision ID: d91ce5a740b2
Revises: 04289c31bdda
Create Date: 2026-12-16 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d91ce5a740b2"
down_revision: Union[str, Sequence[str], None] = "04289c31bdda"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "idx_mapping_reverse_lookup",
        "conversion_mapping",
        [
            "source_dialect_id",
            "target_dialect_id",
            "category_id",
            "is_active",
            sa.text("upper(target_value)"),
        ],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "idx_mapping_reverse_lookup",
        table_name="conversion_mapping",
    )
