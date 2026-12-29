from flask_wtf import FlaskForm


class UserActionForm(FlaskForm):
    """Hanya CSRF: tombol nonaktifkan / aktifkan / buka kunci / hapus akun (#68)."""
