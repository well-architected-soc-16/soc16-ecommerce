"""Simpan & baca file bukti transfer (issue #37, Figma 3.05 / 4.05).

Aturan keamanan:
- Hanya JPG/PNG, maks. 2 MB. Jenis file ditentukan dari ISI file (Pillow), bukan nama/ekstensi atau
  Content-Type kiriman browser. File palsu (mis. shell.php diganti shell.jpg) gagal dibuka Pillow -> ditolak.
- Gambar disimpan ULANG (decode lalu encode): metadata EXIF/teks dibuang dan sisa data tersembunyi di
  belakang gambar ikut hilang. Orientasi EXIF diterapkan dulu supaya foto tidak terbalik.
- Nama file acak (bukan nama asli), di folder di luar web root (PAYMENT_UPLOAD_DIR, default instance/),
  tidak ikut git. File hanya disajikan lewat route admin (routes/admin_payments.py).
- Batas piksel mencegah "decompression bomb" (gambar kecil yang mengembang jadi raksasa di memori).
"""
import io
import os
import re
import secrets

from flask import current_app
from PIL import Image, ImageOps, UnidentifiedImageError
from werkzeug.utils import secure_filename

MAX_BYTES = 2 * 1024 * 1024
MAX_PIXELS = 40_000_000           # mis. 8000 x 5000
ALLOWED = {"JPEG": ("image/jpeg", ".jpg"), "PNG": ("image/png", ".png")}
STORED_NAME = re.compile(r"[0-9a-f]{32}\.(jpg|png)")


class ProofError(ValueError):
    """Pesan aman untuk ditampilkan ke customer."""


def upload_dir():
    path = current_app.config["PAYMENT_UPLOAD_DIR"]
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def proof_path(stored_name):
    """Path absolut file bukti; nama harus persis format buatan server (cegah path traversal)."""
    if not stored_name or not STORED_NAME.fullmatch(stored_name):
        return None
    return os.path.join(upload_dir(), stored_name)


def _clean_image(data):
    """(bytes hasil simpan ulang, format) atau ProofError."""
    try:
        with Image.open(io.BytesIO(data)) as probe:
            fmt = probe.format
            if fmt not in ALLOWED:
                raise ProofError("File harus gambar JPG atau PNG.")
            if probe.width * probe.height > MAX_PIXELS:
                raise ProofError("Resolusi gambar terlalu besar.")
            probe.verify()  # cek struktur file tanpa decode penuh

        with Image.open(io.BytesIO(data)) as img:
            img.load()
            img = ImageOps.exif_transpose(img)
            out = io.BytesIO()
            if fmt == "JPEG":
                img.convert("RGB").save(out, "JPEG", quality=90)  # tanpa exif= -> EXIF tidak ikut
            else:
                if img.mode not in ("RGB", "RGBA", "L", "LA", "P"):
                    img = img.convert("RGBA")
                img.save(out, "PNG")  # tanpa pnginfo/exif -> chunk teks & EXIF tidak ikut
            return out.getvalue(), fmt
    except ProofError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, ValueError):
        raise ProofError("File bukan gambar JPG/PNG yang valid.")


def save_proof(storage):
    """Validasi + simpan FileStorage. Mengembalikan dict kolom payments.proof_*."""
    data = storage.stream.read(MAX_BYTES + 1)
    if not data:
        raise ProofError("Pilih file bukti transfer.")
    if len(data) > MAX_BYTES:
        raise ProofError("Ukuran file maksimal 2 MB.")

    clean, fmt = _clean_image(data)
    mime, ext = ALLOWED[fmt]
    name = secrets.token_hex(16) + ext
    path = os.path.join(upload_dir(), name)
    with open(path, "xb") as fh:  # x: gagal kalau nama (sangat kebetulan) sudah ada, tidak menimpa
        fh.write(clean)
    os.chmod(path, 0o600)

    original = secure_filename(storage.filename or "")[:255] or None
    return {"proof_filename": name, "proof_mime": mime, "proof_size": len(clean), "proof_original_name": original}


def delete_proof(stored_name):
    path = proof_path(stored_name)
    if path and os.path.isfile(path):
        os.remove(path)
