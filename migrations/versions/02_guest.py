"""Expiring guests and Telegram pairing."""

from alembic import op
import sqlalchemy as sa

revision = "02_guest"
down_revision = "ff9318824eac"


def upgrade():
    for key in ("session_hash", "link_hash"):
        op.add_column("user", sa.Column(key, sa.String(64)))
        op.create_index("uq_user_" + key, "user", [key], unique=True)
    for key in ("expires", "link_until"):
        op.add_column("user", sa.Column(key, sa.DateTime()))
    op.create_index("ix_user_expires", "user", ["expires"])


def downgrade():
    for key in ("uq_user_session_hash", "uq_user_link_hash", "ix_user_expires"):
        op.drop_index(key, table_name="user")
    for key in ("session_hash", "link_hash", "expires", "link_until"):
        op.drop_column("user", key)
