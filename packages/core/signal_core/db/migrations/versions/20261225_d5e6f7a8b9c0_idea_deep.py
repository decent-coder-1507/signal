"""ideas: deep brainstorm detail (research, business, path, assumptions)

Revision ID: d5e6f7a8b9c0
Revises: c4d5e6f7a8b9
Create Date: 2026-12-25 12:00:00
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "d5e6f7a8b9c0"
down_revision = "c4d5e6f7a8b9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ideas", sa.Column("deep", JSONB(), nullable=False, server_default="{}"))


def downgrade() -> None:
    op.drop_column("ideas", "deep")
