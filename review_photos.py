"""Foto ulasan (#70). Memakai pemeriksaan isi file yang sama dengan bukti bayar (payments._clean_image):
JPG/PNG asli saja (dicek Pillow), disimpan ulang tanpa EXIF, nama acak, di luar web root (REVIEW_UPLOAD_DIR).
Foto diperkecil maks 1600 px sisi terpanjang supaya hemat disk. Disajikan lewat route shop.review_photo.
"""
import io
import os
import re
import secrets

from flask import current_app
from PIL import Image

from payments import MAX_BYTES, ProofError, _clean_image

MAX_PHOTOS = 3
MAX_SIDE = 1600
STORED_NAME = re.compile(r"[0-9a-f]{32}\.(jpg|png)")
MIME = {".jpg": "image/jpeg", ".png": "image/png"}


def upload_dir():
    path = current_app.config["REVIEW_UPLOAD_DIR"]
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def photo_path(stored_name):
    """Path absolut; nama harus persis format buatan server (cegah path traversal)."""
    if not stored_name or not STORED_NAME.fullmatch(stored_name):
        return None
    return os.path.join(upload_dir(), stored_name)


def save_photo(storage):
    """Validasi + simpan satu FileStorage. Mengembalikan nama file. ProofError bila ditolak."""
    data = storage.stream.read(MAX_BYTES + 1)
    if not data:
        raise ProofError("File foto kosong.")
    if len(data) > MAX_BYTES:
        raise ProofError("Ukuran tiap foto maksimal 2 MB.")
    try:
        clean, fmt = _clean_image(data)
    except ProofError as e:
        raise ProofError(str(e).replace("File", "Foto", 1))

    with Image.open(io.BytesIO(clean)) as img:
        if max(img.size) > MAX_SIDE:
            img.thumbnail((MAX_SIDE, MAX_SIDE))
            out = io.BytesIO()
            img.save(out, "JPEG" if fmt == "JPEG" else "PNG", **({"quality": 85} if fmt == "JPEG" else {}))
            clean = out.getvalue()

    name = secrets.token_hex(16) + (".jpg" if fmt == "JPEG" else ".png")
    path = os.path.join(upload_dir(), name)
    with open(path, "xb") as fh:
        fh.write(clean)
    os.chmod(path, 0o600)
    return name


def delete_photo(stored_name):
    path = photo_path(stored_name)
    if path and os.path.isfile(path):
        os.remove(path)
