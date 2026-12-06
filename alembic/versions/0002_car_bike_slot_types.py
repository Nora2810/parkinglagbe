"""Slot types Car / Bike (type restrictions). Data-only: slot_type is a VARCHAR, no DDL needed.

Old 'standard' slots become 'car' slots. The rates table keeps its 'standard' rows; Car and Bike
slots are priced from them.

Revision ID: 0002
Revises: 0001
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("UPDATE slots SET slot_type = 'car' WHERE slot_type = 'standard'")


def downgrade() -> None:
    op.execute("UPDATE slots SET slot_type = 'standard' WHERE slot_type IN ('car', 'bike')")
