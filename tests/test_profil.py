"""Profil #74: ubah data, ganti password (sesi lain keluar), admin baca-saja + CLI, sesi habis 30 menit."""
from datetime import timedelta

from extensions import db
from models import AuditLog, User
from tests.test_checkout import _client, _get, shop  # noqa: F401

PW = "password-uji-123"


def _login(app, user_id):
    """Sesi 'perangkat' baru (validator email menolak domain .test, jadi tidak lewat form /login).
    Request pertama memasang token sesi (pwt) dari hash password saat itu."""
    client = _client(app, user_id)
    assert client.get("/pesanan").status_code == 200
    return client


def _events(app, name):
    with app.app_context():
        return [e.detail for e in db.session.execute(db.select(AuditLog).filter_by(event=name)).scalars()]


def test_halaman_dan_ubah_profil(shop):  # noqa: F811
    app, ids, _ = shop
    budi = _login(app, ids["budi"])
    html = budi.get("/profil").get_data(as_text=True)
    assert "Profil pribadi" in html and "Simpan profil" in html and "Menunggu pembayaran" in html
    assert "Ganti password" in budi.get("/profil?tab=akun").get_data(as_text=True)
    assert budi.get("/profil?tab=%27--").status_code == 200

    budi.post("/profil", data={"name": "  Budi Baru  ", "phone": "0812-9999-0000", "email": "evil@x.test"})
    u = _get(app, User, id=ids["budi"])
    assert (u.name, u.phone, u.email) == ("Budi Baru", "0812-9999-0000", "budi@contoh.test")
    assert _events(app, "profile_updated")[0]["fields"] == ["name", "phone"]

    for bad in ({"name": "", "phone": ""}, {"name": "B", "phone": ""}, {"name": "Budi", "phone": "abc"},
                {"name": "x" * 101, "phone": ""}):
        assert "is-invalid" not in budi.post("/profil", data=bad).get_data(as_text=True)
    assert _get(app, User, id=ids["budi"]).name == "Budi Baru"

    budi.post("/profil", data={"name": "<script>alert(1)</script>", "phone": ""})
    page = budi.get("/profil").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;" in page


def test_ganti_password_dan_sesi_lain_keluar(shop):  # noqa: F811
    app, ids, _ = shop
    phone, laptop = _login(app, ids["budi"]), _login(app, ids["budi"])

    # validasi
    for bad in ({"old_password": PW, "new_password": "pendek1", "confirm": "pendek1"},
                {"old_password": PW, "new_password": "hanyahuruf", "confirm": "hanyahuruf"},
                {"old_password": PW, "new_password": "baru-sekali-1", "confirm": "beda-sekali-2"},
                {"old_password": PW, "new_password": PW, "confirm": PW}):
        laptop.post("/profil/password", data=bad)
    assert _get(app, User, id=ids["budi"]).check_password(PW)

    laptop.post("/profil/password", data={"old_password": PW, "new_password": "rahasia-baru-99", "confirm": "rahasia-baru-99"})
    u = _get(app, User, id=ids["budi"])
    assert u.check_password("rahasia-baru-99") and not u.check_password(PW)
    assert laptop.get("/pesanan").status_code == 200          # sesi yang mengganti tetap masuk
    assert "/login" in phone.get("/pesanan").headers["Location"]  # perangkat lain otomatis keluar
    assert _events(app, "password_changed")
    assert "rahasia-baru-99" not in str(_events(app, "password_changed"))


def test_password_lama_salah_dihitung_dan_mengunci(shop):  # noqa: F811
    app, ids, _ = shop
    budi = _login(app, ids["budi"])
    for _ in range(4):
        page = budi.post("/profil/password", data={"old_password": "salah-123", "new_password": "baru-sekali-1",
                                                   "confirm": "baru-sekali-1"})
        assert "Password lama salah" in page.get_data(as_text=True)
    last = budi.post("/profil/password", data={"old_password": "salah-123", "new_password": "baru-sekali-1",
                                               "confirm": "baru-sekali-1"})
    assert "/login" in last.headers["Location"]
    u = _get(app, User, id=ids["budi"])
    assert u.locked_until is not None and u.check_password(PW)
    assert len(_events(app, "password_change_failed")) == 5 and _events(app, "account_locked")


def test_admin_baca_saja_dan_cli(shop):  # noqa: F811
    app, ids, _ = shop
    admin = _client(app, ids["admin"])
    html = admin.get("/profil").get_data(as_text=True)
    assert "Info akun" in html and "Keamanan" in html and "ganti-password-admin" in html and "Simpan profil" not in html
    assert admin.post("/profil", data={"name": "Hacker", "phone": ""}).status_code == 403
    assert admin.post("/profil/password", data={"old_password": PW, "new_password": "x1234567", "confirm": "x1234567"}).status_code == 403
    assert _get(app, User, id=ids["admin"]).name != "Hacker"

    runner = app.test_cli_runner()
    assert runner.invoke(args=["ganti-password-admin", "budi@contoh.test"], input="admin-baru-12345\nadmin-baru-12345\n").exit_code != 0
    assert runner.invoke(args=["ganti-password-admin", "admin@contoh.test"], input="pendek1\npendek1\n").exit_code != 0
    result = runner.invoke(args=["ganti-password-admin", "admin@contoh.test"], input="admin-baru-12345\nadmin-baru-12345\n")
    assert result.exit_code == 0 and _get(app, User, id=ids["admin"]).check_password("admin-baru-12345")


def test_sesi_habis_setelah_30_menit_diam(shop):  # noqa: F811
    app, ids, _ = shop
    assert app.config["PERMANENT_SESSION_LIFETIME"] == timedelta(minutes=30)
    budi = _login(app, ids["budi"])
    cookie = budi.get_cookie("session")
    assert cookie.expires is not None  # sesi permanen berbatas waktu, bukan sesi browser tanpa batas
    with app.test_request_context():  # login lewat start_session juga permanen
        from flask import session
        from routes.auth import start_session
        start_session(db.session.get(User, ids["budi"]))
        assert session.permanent and session["pwt"]
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(seconds=-1)  # simulasikan sudah lewat 30 menit
    assert "/login" in budi.get("/pesanan").headers["Location"]
