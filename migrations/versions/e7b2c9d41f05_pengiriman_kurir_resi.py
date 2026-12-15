"""pengiriman kurir resi

Revision ID: e7b2c9d41f05
Revises: c4f1a7d2e9b3
Create Date: 2026-12-15 21:00:00

Issue #62 (pilih kurir + ongkir di checkout, no. resi saat dikirim):
- orders.courier (varchar 20, NULL untuk pesanan lama) + CHECK ck_orders_courier (ditulis manual,
  autogenerate tidak mendeteksi CHECK).
- orders.tracking_number (varchar 30, NULL sampai admin mengirim pesanan).
Konstanta disalin, tidak import dari models.
"""
from alembic import op
import sqlalchemy as sa


revision = "e7b2c9d41f05"
down_revision = "c4f1a7d2e9b3"
branch_labels = None
depends_on = None

COURIERS = "courier IN ('store', 'sicepat_reg', 'jnt_ez', 'jne_reg')"


def upgrade():
    with op.batch_alter_table("orders", schema=None) as batch_op:
        batch_op.add_column(sa.Column("courier", sa.String(length=20), nullable=True))
        batch_op.add_column(sa.Column("tracking_number", sa.String(length=30), nullable=True))
    op.create_check_constraint(op.f("ck_orders_courier"), "orders", COURIERS)


def downgrade():
    op.drop_constraint(op.f("ck_orders_courier"), "orders", type_="check")
    with op.batch_alter_table("orders", schema=None) as batch_op:
        batch_op.drop_column("tracking_number")
        batch_op.drop_column("courier")
