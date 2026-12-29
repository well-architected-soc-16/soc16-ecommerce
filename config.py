import os
from datetime import timedelta

from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

load_dotenv()


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY")
    DATABASE_URL = os.environ.get("DATABASE_URL")

    if not SECRET_KEY or not DATABASE_URL:
        raise RuntimeError("SECRET_KEY dan DATABASE_URL wajib diisi di .env")

    SQLALCHEMY_DATABASE_URI = DATABASE_URL
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    # Secure: cookie sesi hanya dikirim lewat HTTPS. Wajib 1 di server (di belakang Nginx TLS);
    # 0 di laptop karena flask run memakai http://127.0.0.1.
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "0") == "1"
    # Sesi habis setelah 30 menit tanpa aktivitas (#74, Figma 4.09). Flask memeriksa umur cookie di server
    # (tanda tangan berstempel waktu); tiap request memperbarui umurnya (SESSION_REFRESH_EACH_REQUEST).
    PERMANENT_SESSION_LIFETIME = timedelta(minutes=int(os.environ.get("SESSION_IDLE_MINUTES", "30")))

    AUDIT_LOG_PATH = os.environ.get("AUDIT_LOG_PATH", "logs/audit.log")
    TRUST_PROXY = os.environ.get("TRUST_PROXY", "0") == "1"

    # Bukti transfer (#37): di luar folder static & tidak ikut git (instance/ ada di .gitignore)
    PAYMENT_UPLOAD_DIR = os.environ.get("PAYMENT_UPLOAD_DIR") or os.path.join(BASE_DIR, "instance", "bukti-bayar")
    # Foto ulasan (#70): di luar folder static & tidak ikut git
    REVIEW_UPLOAD_DIR = os.environ.get("REVIEW_UPLOAD_DIR") or os.path.join(BASE_DIR, "instance", "foto-ulasan")
    # Foto produk: di luar folder static & tidak ikut git
    PRODUCT_UPLOAD_DIR = os.environ.get("PRODUCT_UPLOAD_DIR") or os.path.join(BASE_DIR, "instance", "foto-produk")
    # Batas ukuran request: 1 file dibatasi 2 MB (payments.py), ulasan maks 3 foto -> 3 x 2 MB + isian form.
    # Nginx: client_max_body_size minimal 8m.
    MAX_CONTENT_LENGTH = 7 * 1024 * 1024

    # Kop nota pesanan (#75, Figma 3.15). Telepon/situs kosong = barisnya tidak ditampilkan.
    STORE_ADDRESS = os.environ.get("STORE_ADDRESS") or "Jl. Ahmad Yani, Batam Kota 29461"
    STORE_PHONE = os.environ.get("STORE_PHONE", "")
    STORE_SITE = os.environ.get("STORE_SITE", "")

    # Rekening tujuan transfer (Figma 3.05). Kosong = tampil teks contoh "Bank ••• · 000 0000 000".
    BANK_NAME = os.environ.get("BANK_NAME", "")
    BANK_ACCOUNT = os.environ.get("BANK_ACCOUNT", "")
    BANK_HOLDER = os.environ.get("BANK_HOLDER", "Pururuna")

    # Midtrans Snap SANDBOX (#54, Modul 10). Kosong = metode "Bayar otomatis" tidak ditampilkan.
    # Server Key rahasia: hanya di .env (jangan commit/log/screenshot). Izin minimal: Snap Write, Core API Read.
    MIDTRANS_SERVER_KEY = os.environ.get("MIDTRANS_SERVER_KEY", "")
    MIDTRANS_CLIENT_KEY = os.environ.get("MIDTRANS_CLIENT_KEY", "")

    # Catatan Num WhatsApp toko (harus 62xxx). if Kosong = tombol WA tidak ditampilkan.
    WA_TOKO = os.environ.get("WA_TOKO", "")
