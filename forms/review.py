from flask_wtf import FlaskForm
from flask_wtf.file import MultipleFileField
from wtforms import RadioField, SubmitField, TextAreaField
from wtforms.validators import DataRequired, Length, Optional

RATING_CHOICES = [(5, "5"), (4, "4"), (3, "3"), (2, "2"), (1, "1")]  # urutan terbalik untuk bintang CSS


class ReviewForm(FlaskForm):
    """Figma 3.01 "Tulis ulasan". Rating whitelist 1–5 (RadioField menolak nilai lain); kelayakan & kepemilikan dicek di route."""
    rating = RadioField("Rating", choices=RATING_CHOICES, coerce=int,
                        validators=[DataRequired(message="Pilih rating 1–5 bintang.")])
    comment = TextAreaField(
        "Ulasan",
        validators=[Optional(), Length(max=1000, message="Ulasan maksimal 1000 karakter.")],
    )
    photos = MultipleFileField("Foto (opsional, maks 3)")
    submit = SubmitField("Kirim ulasan")


class ReviewDeleteForm(FlaskForm):
    """Hanya CSRF: hapus ulasan sendiri."""
