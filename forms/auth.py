from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, SubmitField
from wtforms.validators import DataRequired, Email, Length, EqualTo, Optional, Regexp


class RegisterForm(FlaskForm):
    name = StringField("Nama", validators=[DataRequired(), Length(max=100)])
    email = StringField("Email", validators=[DataRequired(), Email(), Length(max=255)])
    password = PasswordField(
        "Password",
        validators=[
            DataRequired(),
            Length(min=8, max=128, message="Password 8–128 karakter"),
            Regexp(r"^(?=.*[A-Za-z])(?=.*\d).+$", message="Password harus berisi huruf dan angka"),
        ],
    )
    confirm = PasswordField(
        "Konfirmasi Password",
        validators=[DataRequired(), EqualTo("password", message="Password tidak sama")],
    )
    submit = SubmitField("Daftar")


class LoginForm(FlaskForm):
    email = StringField("Email", validators=[DataRequired(), Email(), Length(max=255)])
    password = PasswordField("Password", validators=[DataRequired(), Length(max=128)])
    submit = SubmitField("Masuk")


PHONE_PATTERN = r"^\+?[0-9][0-9 \-]{7,18}$"  # sama dengan CheckoutForm & AddressForm
PASSWORD_RULES = [
    DataRequired(message="Isi password baru."),
    Length(min=8, max=128, message="Password 8–128 karakter"),
    Regexp(r"^(?=.*[A-Za-z])(?=.*\d).+$", message="Password harus berisi huruf dan angka"),
]


class ProfileForm(FlaskForm):
    """Figma 3.08 Profil pribadi. Email tidak bisa diubah (bukan field form)."""
    name = StringField("Nama", validators=[DataRequired(message="Nama wajib diisi."),
                                           Length(min=2, max=100, message="Nama 2–100 karakter")])
    phone = StringField("No. HP", validators=[
        Optional(), Length(max=20),
        Regexp(PHONE_PATTERN, message="No. HP hanya angka (boleh +, spasi, -), 8–20 karakter"),
    ])
    submit = SubmitField("Simpan profil")


class ChangePasswordForm(FlaskForm):
    """Figma 3.09 Info akun → Ganti password. Password lama dicek di route (salah = dihitung login gagal)."""
    old_password = PasswordField("Password lama", validators=[DataRequired(message="Isi password lama."), Length(max=128)])
    new_password = PasswordField("Password baru", validators=PASSWORD_RULES)
    confirm = PasswordField("Konfirmasi password baru", validators=[
        DataRequired(message="Ulangi password baru."), EqualTo("new_password", message="Konfirmasi password tidak sama"),
    ])
    submit = SubmitField("Ganti password")
