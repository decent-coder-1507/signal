"""ideas: two-week POC sprint fields (GOALS step 4)

Revision ID: c4d5e6f7a8b9
Revises: b7c1d2e3f4a5
Create Date: 2026-11-28 22:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "c4d5e6f7a8b9"
down_revision = "b7c1d2e3f4a5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ideas", sa.Column("sprint_started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("ideas", sa.Column("sprint_ends_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("ideas", sa.Column("shipped_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("ideas", sa.Column("repo_url", sa.Text(), nullable=True))


def downgrade() -> None:
    for c in ("repo_url", "shipped_at", "sprint_ends_at", "sprint_started_at"):
        op.drop_column("ideas", c)
