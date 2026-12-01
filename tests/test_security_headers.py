"""Header keamanan (issue #42) dan syarat CSP ketat (issue #40)."""
import re
from pathlib import Path

import pytest

from app import CSP

EXPECTED = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "geolocation=(), camera=(), microphone=()",
}

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"


def assert_security_headers(response):
    for name, value in EXPECTED.items():
        assert response.headers.get(name) == value, f"{name} salah/tidak ada"
    # HSTS diatur Nginx, bukan aplikasi
    assert "Strict-Transport-Security" not in response.headers


def test_csp_isi_sesuai_kebijakan():
    for directive in (
        "default-src 'self'", "script-src 'self'", "style-src 'self'", "img-src 'self' data:",
        "frame-ancestors 'none'", "base-uri 'self'", "form-action 'self'",
    ):
        assert directive in CSP
    assert "unsafe-inline" not in CSP and "unsafe-eval" not in CSP and "*" not in CSP


def test_header_di_file_statis(client):
    response = client.get("/static/css/app.css")
    assert response.status_code == 200
    assert_security_headers(response)


def test_header_di_halaman_404(client):
    response = client.get("/halaman-yang-tidak-ada")
    assert response.status_code == 404
    assert_security_headers(response)


def test_header_di_post_ditolak(client):
    # POST tanpa CSRF ditolak (400) tetapi tetap membawa header
    response = client.post("/logout")
    assert response.status_code in (400, 405)
    assert_security_headers(response)


@pytest.mark.parametrize("path", sorted(str(p.relative_to(TEMPLATES)) for p in TEMPLATES.rglob("*.html")))
def test_template_tanpa_inline_dan_aset_luar(path):
    """Template tidak boleh memakai sesuatu yang diblokir CSP (lihat CLAUDE.md bagian CSS)."""
    source = (TEMPLATES / path).read_text(encoding="utf-8")
    # Buang blok/komentar Jinja ({% ... %}, {# ... #}) supaya variabel Jinja bernama "style" tidak ikut terdeteksi
    source = re.sub(r"\{%.*?%\}|\{#.*?#\}", "", source, flags=re.S)
    # HTML tidak peka huruf besar/kecil (<SCRIPT>, onClick=, JavaScript:) -> semua pola pakai IGNORECASE
    flags = re.IGNORECASE
    assert not re.search(r"\sstyle\s*=", source, flags), "atribut style= inline"
    assert not re.search(r"<style[\s>]", source, flags), "tag <style> inline"
    assert not re.search(r"<script(?![^>]*\bsrc\s*=)[^>]*>", source, flags), "<script> inline tanpa src"
    assert not re.search(r"\son[a-z]+\s*=", source, flags), "event handler inline (onclick=, dll.)"
    assert not re.search(r"javascript:", source, flags), "URL javascript:"
    assert not re.search(r"<iframe", source, flags), "<iframe>"
    for host in ("cdn.tailwindcss.com", "fonts.googleapis.com", "fonts.gstatic.com", "cdn.jsdelivr", "unpkg.com"):
        assert host not in source.lower(), f"aset luar {host}"


@pytest.mark.parametrize("path", ["/", "/produk", "/produk?q=zzz-tidak-ada", "/login", "/register"])
def test_halaman_utama_bawa_header(client, has_db, path):
    if not has_db:
        pytest.skip("butuh TEST_DATABASE_URL (PostgreSQL dengan skema terbaru)")
    response = client.get(path)
    assert response.status_code == 200
    assert_security_headers(response)
    html = response.get_data(as_text=True)
    assert " style=" not in html and "<iframe" not in html
