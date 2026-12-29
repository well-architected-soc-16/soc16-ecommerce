from flask_wtf import FlaskForm
from wtforms import BooleanField, StringField, SubmitField, TextAreaField
from wtforms.validators import DataRequired, Length, Regexp

PHONE_PATTERN = r"^\+?[0-9][0-9 \-]{7,18}$"  # sama dengan CheckoutForm


class AddressForm(FlaskForm):
    """Buku alamat (#64). Kepemilikan dicek di route (user_id), bukan di form."""
    label = StringField(
        "Label", validators=[DataRequired(message="Isi label, mis. Rumah atau Kantor."), Length(max=30, message="Label maks 30 karakter")]
    )
    recipient_name = StringField(
        "Nama penerima", validators=[DataRequired(message="Nama penerima wajib diisi."), Length(max=100)]
    )
    recipient_phone = StringField(
        "No. HP",
        validators=[
            DataRequired(message="No. HP wajib diisi."),
            Length(max=20),
            Regexp(PHONE_PATTERN, message="No. HP hanya angka (boleh +, spasi, -), 8–20 karakter"),
        ],
    )
    address = TextAreaField(
        "Alamat lengkap",
        validators=[DataRequired(message="Alamat wajib diisi."), Length(min=10, max=500, message="Alamat 10–500 karakter")],
    )
    is_default = BooleanField("Jadikan alamat utama")
    submit = SubmitField("Simpan alamat")


class AddressActionForm(FlaskForm):
    """Hanya CSRF, untuk tombol hapus / jadikan utama."""
