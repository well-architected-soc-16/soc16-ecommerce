"""Halaman error Pururuna (#72, Figma 3.11 404, 3.12 403, 3.13 500) + 400 (CSRF/permintaan rusak) & 405.

- Tidak pernah menampilkan stack trace / detail teknis (CLAUDE.md). Status code tetap benar.
- Template errors/* berdiri sendiri (tidak extends base.html) dan tidak menjalankan query DB, jadi tetap
  tampil walau database sedang bermasalah.
- 500: sesi DB di-rollback dulu, lalu dibuat kode kejadian acak (mis. 7F3A-21C9). Kode yang sama tampil ke
  user dan tercatat di log aplikasi (traceback) + audit `server_error`, supaya laporan user bisa dicocokkan SOC.
- Mode --debug (dev) tidak terpengaruh: Flask menampilkan debugger seperti biasa.
"""
import logging
import secrets

from flask import render_template, request
from flask_wtf.csrf import CSRFError

from audit import catat
from extensions import db

log = logging.getLogger("ecommerce.errors")

PAGES = {
    400: ("Permintaan tidak valid", "Formulir kedaluwarsa atau rusak. Muat ulang halaman lalu coba lagi."),
    403: ("Akses ditolak", "Halaman ini bukan untuk akunmu. Percobaan akses dicatat untuk keamanan akun dan toko."),
    404: ("Halaman tidak ditemukan", "Mungkin alamatnya salah ketik atau produknya sudah tidak dijual lagi."),
    405: ("Cara akses tidak didukung", "Halaman ini tidak bisa dibuka dengan cara itu. Kembali ke beranda lalu coba lagi."),
    500: ("Ada yang salah di server kami",
          "Coba muat ulang beberapa saat lagi. Kalau masih terjadi, hubungi admin dan sebutkan kode kejadian di bawah."),
}


def incident_code():
    raw = secrets.token_hex(4).upper()
    return f"{raw[:4]}-{raw[4:]}"


def _page(code, incident=None):
    title, message = PAGES[code]
    return render_template("errors/error.html", code=code, title=title, message=message, incident=incident), code


def _server_error(error):
    try:
        db.session.rollback()
    except Exception:  # noqa: BLE001  koneksi DB bisa saja yang rusak
        pass
    code = incident_code()
    original = getattr(error, "original_exception", None) or error
    log.error("server_error incident=%s path=%s", code, request.path, exc_info=original)
    catat("server_error", incident=code, path=request.path[:200], method=request.method,
          error=type(original).__name__)
    return _page(500, incident=code)


def register_error_pages(app):
    for code in (400, 403, 404, 405):
        app.register_error_handler(code, lambda e, c=code: _page(c))
    app.register_error_handler(CSRFError, lambda e: _page(400))
    # Exception tak tertangani -> Flask memanggil handler 500 (hanya di luar --debug/TESTING; di --debug tetap debugger)
    app.register_error_handler(500, _server_error)
