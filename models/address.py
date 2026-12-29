from extensions import db
from models._base import now_utc

MAX_ADDRESSES = 5  # per user (dicek di route, bukan DB)


class Address(db.Model):
    """Buku alamat customer (#64). Pesanan TIDAK merujuk ke tabel ini: data penerima disalin
    (snapshot) ke orders saat checkout, jadi ubah/hapus alamat tidak mengubah pesanan lama.

    Satu alamat utama per user dijaga UNIQUE parsial (user_id) WHERE is_default.
    """
    __tablename__ = "addresses"
    __table_args__ = (
        db.Index(
            "uq_addresses_user_id_default", "user_id", unique=True,
            postgresql_where=db.text("is_default"), sqlite_where=db.text("is_default"),
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    label = db.Column(db.String(30), nullable=False)  # mis. Rumah, Kantor, Kos
    recipient_name = db.Column(db.String(100), nullable=False)
    recipient_phone = db.Column(db.String(20), nullable=False)
    address = db.Column(db.Text, nullable=False)
    is_default = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now_utc)

    # Relasi satu arah: hapus user ditangani DB (CASCADE)
    user = db.relationship("User")
