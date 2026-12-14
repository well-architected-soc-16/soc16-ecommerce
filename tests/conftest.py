"""Konfigurasi pytest.

Uji header & template tidak butuh database (memakai SQLite di memori).
Uji halaman lengkap (beranda, katalog, login, ...) butuh PostgreSQL berisi skema terbaru:
    TEST_DATABASE_URL=postgresql+psycopg://ecom:...@localhost/ecommerce pytest
Tanpa TEST_DATABASE_URL, uji itu dilewati (skip). Uji hanya membaca (GET), tidak mengubah data.
"""
import os
import tempfile

import pytest

# Wajib diisi SEBELUM app diimpor (config.py membaca env saat import; load_dotenv tidak menimpa env yang sudah ada).
os.environ["SECRET_KEY"] = "kunci-khusus-uji-bukan-rahasia"
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "sqlite://")
os.environ["AUDIT_LOG_PATH"] = os.path.join(tempfile.gettempdir(), "pururuna-test-audit.log")
os.environ["TRUST_PROXY"] = "0"
os.environ["SESSION_COOKIE_SECURE"] = "0"
# Kunci Midtrans dari .env laptop tidak boleh terbawa ke tes (tes memakai FakeSnap, tanpa kunci asli)
os.environ["MIDTRANS_SERVER_KEY"] = ""
os.environ["MIDTRANS_CLIENT_KEY"] = ""

from app import create_app  # noqa: E402


@pytest.fixture(scope="session")
def app():
    app = create_app()
    app.config.update(TESTING=True)
    return app


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture(scope="session")
def has_db():
    return "TEST_DATABASE_URL" in os.environ
