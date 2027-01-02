"""Invalidate previous sessions after a password change."""

import sqlalchemy as sa

from alembic import op

revision = "d74ed1b327ac"
down_revision = "59d6f40e5a6c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("session_version", sa.Integer(), server_default="0", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("users", "session_version")
