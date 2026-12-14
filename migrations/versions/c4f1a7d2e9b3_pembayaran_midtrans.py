"""pembayaran midtrans

Revision ID: c4f1a7d2e9b3
Revises: dba83dd2874e
Create Date: 2026-12-14 22:00:00

Issue #54 (Midtrans Snap Sandbox, Modul 10):
- payments.method boleh "midtrans" (CHECK ck_payments_method diganti).
- payments.proof_filename boleh NULL (pembayaran Midtrans tidak punya file bukti).
- Kolom baru: snap_token, gateway_status, gateway_payment_type, gateway_transaction_id, gateway_checked_at.

Downgrade gagal jelas bila sudah ada baris method "midtrans" (tidak dihapus diam-diam).
Konstanta disalin, tidak import dari models.
"""
from alembic import op
import sqlalchemy as sa


revision = "c4f1a7d2e9b3"
down_revision = "dba83dd2874e"
branch_labels = None
depends_on = None

OLD_METHODS = "method IN ('bank_transfer', 'ewallet')"
NEW_METHODS = "method IN ('bank_transfer', 'ewallet', 'midtrans')"


def upgrade():
    op.drop_constraint(op.f("ck_payments_method"), "payments", type_="check")
    op.create_check_constraint(op.f("ck_payments_method"), "payments", NEW_METHODS)
    with op.batch_alter_table("payments", schema=None) as batch_op:
        batch_op.alter_column("proof_filename", existing_type=sa.String(length=255), nullable=True)
        batch_op.add_column(sa.Column("snap_token", sa.String(length=100), nullable=True))
        batch_op.add_column(sa.Column("gateway_status", sa.String(length=30), nullable=True))
        batch_op.add_column(sa.Column("gateway_payment_type", sa.String(length=30), nullable=True))
        batch_op.add_column(sa.Column("gateway_transaction_id", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("gateway_checked_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT 1 FROM payments WHERE method = 'midtrans' LIMIT 1")).first():
        raise RuntimeError("Ada pembayaran method 'midtrans'. Hapus/pindahkan dulu sebelum downgrade.")
    with op.batch_alter_table("payments", schema=None) as batch_op:
        batch_op.drop_column("gateway_checked_at")
        batch_op.drop_column("gateway_transaction_id")
        batch_op.drop_column("gateway_payment_type")
        batch_op.drop_column("gateway_status")
        batch_op.drop_column("snap_token")
        batch_op.alter_column("proof_filename", existing_type=sa.String(length=255), nullable=False)
    op.drop_constraint(op.f("ck_payments_method"), "payments", type_="check")
    op.create_check_constraint(op.f("ck_payments_method"), "payments", OLD_METHODS)
