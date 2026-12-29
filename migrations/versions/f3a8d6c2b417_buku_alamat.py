"""buku alamat

Revision ID: f3a8d6c2b417
Revises: e7b2c9d41f05
Create Date: 2026-12-15 21:30:00

Issue #64: tabel addresses (buku alamat customer) + UNIQUE parsial satu alamat utama per user.
"""
from alembic import op
import sqlalchemy as sa


revision = "f3a8d6c2b417"
down_revision = "e7b2c9d41f05"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "addresses",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("label", sa.String(length=30), nullable=False),
        sa.Column("recipient_name", sa.String(length=100), nullable=False),
        sa.Column("recipient_phone", sa.String(length=20), nullable=False),
        sa.Column("address", sa.Text(), nullable=False),
        sa.Column("is_default", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_addresses_user_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_addresses")),
    )
    with op.batch_alter_table("addresses", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_addresses_user_id"), ["user_id"], unique=False)
        batch_op.create_index(
            "uq_addresses_user_id_default", ["user_id"], unique=True,
            postgresql_where=sa.text("is_default"), sqlite_where=sa.text("is_default"),
        )


def downgrade():
    with op.batch_alter_table("addresses", schema=None) as batch_op:
        batch_op.drop_index("uq_addresses_user_id_default", postgresql_where=sa.text("is_default"),
                            sqlite_where=sa.text("is_default"))
        batch_op.drop_index(batch_op.f("ix_addresses_user_id"))
    op.drop_table("addresses")
