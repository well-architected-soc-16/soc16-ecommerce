from flask_wtf import FlaskForm
from flask_wtf.file import FileField, FileRequired
from wtforms import BooleanField, RadioField, StringField, SubmitField, TextAreaField
from wtforms.validators import DataRequired, Length, Optional, Regexp

from models import SHIPPING_METHODS, TRACKING_PATTERN


class CheckoutForm(FlaskForm):
    """Figma 3.04. Harga, jumlah, dan total TIDAK ada di form: dihitung ulang server dari keranjang."""
    recipient_name = StringField(
        "Nama penerima", validators=[DataRequired(message="Nama penerima wajib diisi."), Length(max=100)]
    )
    recipient_phone = StringField(
        "No. HP",
        validators=[
            DataRequired(message="No. HP wajib diisi."),
            Length(max=20),
            Regexp(r"^\+?[0-9][0-9 \-]{7,18}$", message="No. HP hanya angka (boleh +, spasi, -), 8–20 karakter"),
        ],
    )
    shipping_address = TextAreaField(
        "Alamat lengkap",
        validators=[DataRequired(message="Alamat wajib diisi."), Length(min=10, max=500, message="Alamat 10–500 karakter")],
    )
    note = TextAreaField("Catatan untuk penjual (opsional)", validators=[Optional(), Length(max=500)])
    # Buku alamat (#64): id alamat tersimpan atau "new". Kepemilikan dicek di route (user_id), bukan di sini.
    address_id = StringField(default="new", filters=[lambda v: (v or "new").strip()], validators=[Length(max=12)])
    save_address = BooleanField("Simpan ke buku alamat")
    address_label = StringField("Label alamat", default="Rumah", validators=[Optional(), Length(max=30, message="Label maks 30 karakter")])
    # Kurir (#62): whitelist dari SHIPPING_METHODS; ongkirnya diambil server dari tabel yang sama, bukan dari form
    courier = RadioField(
        "Kurir",
        choices=[(key, m["label"]) for key, m in SHIPPING_METHODS.items()],
        default="store",
        validators=[DataRequired(message="Pilih kurir.")],
    )
    # Pilihan diisi route: transfer bank selalu ada, Midtrans hanya bila kuncinya diisi (#54).
    # Whitelist tetap dicek WTForms (nilai lain ditolak "Not a valid choice").
    method = RadioField(
        "Metode pembayaran",
        choices=[("bank_transfer", "Transfer bank")],
        default="bank_transfer",
        validators=[DataRequired(message="Pilih metode pembayaran.")],
    )
    submit = SubmitField("Buat pesanan")

    def uses_saved_address(self):
        return self.address_id.data != "new"

    def validate(self, extra_validators=None):
        if self.uses_saved_address():
            # Data penerima diambil server dari alamat tersimpan milik user, jadi isian manual tidak wajib
            for f in (self.recipient_name, self.recipient_phone, self.shipping_address):
                f.validators = [Optional()]
            if not self.address_id.data.isdigit():
                self.address_id.data = "invalid"
        return super().validate(extra_validators)


class ProofForm(FlaskForm):
    """Figma 3.05. Isi file dicek di payments.save_proof (bukan hanya ekstensi/MIME dari browser)."""
    proof = FileField("Bukti transfer", validators=[FileRequired(message="Pilih file bukti transfer.")])
    submit = SubmitField("Kirim bukti bayar")


class ReceivedForm(FlaskForm):
    """Hanya CSRF: tombol "Pesanan diterima" (#66)."""


class CancelOrderForm(FlaskForm):
    submit = SubmitField("Ya, batalkan pesanan")


class VerifyPaymentForm(FlaskForm):
    submit = SubmitField("Terima pembayaran")


class RejectPaymentForm(FlaskForm):
    reason = TextAreaField(
        "Alasan penolakan",
        validators=[DataRequired(message="Isi alasan penolakan."), Length(min=5, max=500, message="Alasan 5–500 karakter")],
    )
    submit = SubmitField("Tolak pembayaran")


class OrderStatusForm(FlaskForm):
    """Figma 4.03 "Ubah status". Nilai dicek ulang di server (hanya satu langkah maju dari status sekarang)."""
    next_status = StringField("Status berikutnya", validators=[DataRequired(), Length(max=30)])
    # Wajib untuk kurir ekspedisi saat status -> shipped (dicek di route); disimpan huruf besar tanpa spasi
    tracking_number = StringField(
        "No. resi",
        filters=[lambda v: "".join(v.split()).upper() if v else v],
        validators=[Optional(), Regexp(TRACKING_PATTERN, message="No. resi 8–30 karakter: huruf, angka, atau strip.")],
    )
    submit = SubmitField("Simpan status")


class AdminCancelOrderForm(FlaskForm):
    reason = TextAreaField(
        "Alasan pembatalan",
        validators=[DataRequired(message="Isi alasan pembatalan."), Length(min=5, max=500, message="Alasan 5–500 karakter")],
    )
    submit = SubmitField("Batalkan pesanan")
