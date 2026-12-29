"""Atribut cookie sesi: HttpOnly, SameSite=Lax, dan Secure dari SESSION_COOKIE_SECURE."""
import os
import subprocess
import sys

import pytest
from flask import session

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _set_cookie(app):
    """Header Set-Cookie untuk sesi yang baru diisi (tanpa butuh database)."""
    with app.test_request_context("/"):
        session["uji"] = 1
        response = app.make_response("ok")
        app.session_interface.save_session(app, session, response)
        cookies = response.headers.getlist("Set-Cookie")
    assert len(cookies) == 1
    return cookies[0]


def test_cookie_httponly_dan_samesite(app):
    cookie = _set_cookie(app)
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie


def test_cookie_tanpa_secure_di_lokal(app):
    assert app.config["SESSION_COOKIE_SECURE"] is False
    assert "Secure" not in _set_cookie(app)


def test_cookie_secure_saat_diaktifkan(app):
    app.config["SESSION_COOKIE_SECURE"] = True
    try:
        assert "; Secure" in _set_cookie(app)
    finally:
        app.config["SESSION_COOKIE_SECURE"] = False


@pytest.mark.parametrize("nilai,expected", [("1", True), ("0", False), ("", False), ("true", False)])
def test_config_membaca_env(nilai, expected):
    # config.py dibaca saat import -> uji di proses terpisah supaya env benar-benar baru
    env = dict(os.environ, SECRET_KEY="x", DATABASE_URL="sqlite://", SESSION_COOKIE_SECURE=nilai)
    out = subprocess.run(
        [sys.executable, "-c", "from config import Config; print(Config.SESSION_COOKIE_SECURE)"],
        cwd=ROOT, env=env, capture_output=True, text=True, check=True,
    )
    assert out.stdout.strip() == str(expected)
