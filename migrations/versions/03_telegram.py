"""Transactional Telegram receipts and pending replies."""

from alembic import op
import sqlalchemy as sa

revision = "03_telegram"
down_revision = "02_guest"


def upgrade():
    op.create_table(
        "telegram_update",
        sa.Column("bot_id", sa.BigInteger(), primary_key=True),
        sa.Column("update_id", sa.BigInteger(), primary_key=True),
        sa.Column("received", sa.DateTime(), nullable=False),
        sa.Column("replies", sa.LargeBinary()),
        sa.Column("due", sa.DateTime()),
        sa.Column("attempts", sa.Integer(), nullable=False),
    )
    op.create_index("ix_telegram_update_due", "telegram_update", ["due"])


def downgrade():
    op.drop_table("telegram_update")
