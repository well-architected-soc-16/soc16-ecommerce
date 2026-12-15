"""Kelola user admin 4.06–4.07 (#68): nonaktif/aktif, buka kunci, hapus (anonimisasi)."""
from datetime import timedelta

from extensions import db
from models import Address, AuditLog, Cart, CartItem, Order, User, WishlistItem, now_utc
from tests.test_checkout import _client, _get, _order, shop  # noqa: F401


def _events(app, name):
    with app.app_context():
        return [e.detail for e in db.session.execute(db.select(AuditLog).filter_by(event=name)).scalars()]


def test_customer_dan_tamu_ditolak(shop):  # noqa: F811
    app, ids, _ = shop
    budi = _client(app, ids["budi"])
    assert budi.get("/admin/user").status_code == 403
    for url in (f"/admin/user/{ids['sari']}/nonaktifkan", f"/admin/user/{ids['sari']}/hapus"):
        assert budi.post(url).status_code == 403
    assert _get(app, User, id=ids["sari"]).is_active
    assert "/login" in _client(app).get("/admin/user").headers["Location"]


def test_daftar_tab_cari(shop):  # noqa: F811
    app, ids, _ = shop
    admin = _client(app, ids["admin"])
    html = admin.get("/admin/user").get_data(as_text=True)
    assert "budi@contoh.test" in html and "akun Anda" in html and "3 akun" in html
    assert "sari@" not in admin.get("/admin/user?q=budi").get_data(as_text=True)
    assert "budi@" not in admin.get("/admin/user?status=admin").get_data(as_text=True)
    assert "Tidak ada akun yang cocok" in admin.get("/admin/user?q=%25").get_data(as_text=True)
    for url in ("/admin/user?status=%27--", "/admin/user?page=-1", "/admin/user?page=99", "/admin/user?q=" + "x" * 300):
        assert admin.get(url).status_code == 200


def test_nonaktif_langsung_keluar_lalu_aktif(shop):  # noqa: F811
    app, ids, _ = shop
    admin, budi = _client(app, ids["admin"]), _client(app, ids["budi"])
    assert budi.get("/pesanan").status_code == 200
    admin.post(f"/admin/user/{ids['budi']}/nonaktifkan", data={"tab": "customer", "q": "bu"})
    assert not _get(app, User, id=ids["budi"]).is_active
    assert "/login" in budi.get("/pesanan").headers["Location"]  # sesi lama langsung keluar
    login = _client(app).post("/login", data={"email": "budi@contoh.test", "password": "password-uji-123"})
    assert "/login" in (login.headers.get("Location") or "/login")
    assert _events(app, "user_deactivated") == [{"target_user_id": ids["budi"], "target_role": "customer"}]

    admin.post(f"/admin/user/{ids['budi']}/aktifkan")
    assert _get(app, User, id=ids["budi"]).is_active


def test_buka_kunci(shop):  # noqa: F811
    app, ids, _ = shop
    with app.app_context():
        u = db.session.get(User, ids["sari"])
        u.locked_until, u.failed_login_count = now_utc() + timedelta(minutes=15), 0
        db.session.commit()
    admin = _client(app, ids["admin"])
    assert "sari@contoh.test" in admin.get("/admin/user?status=terkunci").get_data(as_text=True)
    admin.post(f"/admin/user/{ids['sari']}/buka-kunci")
    u = _get(app, User, id=ids["sari"])
    assert u.locked_until is None and u.failed_login_count == 0
    assert _events(app, "user_unlocked")[0]["target_user_id"] == ids["sari"]


def test_admin_tidak_bisa_ubah_diri_sendiri(shop):  # noqa: F811
    app, ids, _ = shop
    admin = _client(app, ids["admin"])
    admin.post(f"/admin/user/{ids['admin']}/nonaktifkan")
    assert "tidak bisa menghapus akunmu sendiri" in admin.get(f"/admin/user/{ids['admin']}/hapus").get_data(as_text=True)
    admin.post(f"/admin/user/{ids['admin']}/hapus")
    me = _get(app, User, id=ids["admin"])
    assert me.is_active and me.email == "admin@contoh.test"
    assert len(_events(app, "user_action_rejected")) == 2


def test_hapus_anonimisasi_pesanan_tetap(shop):  # noqa: F811
    app, ids, size_id = shop
    budi, admin = _client(app, ids["budi"]), _client(app, ids["admin"])
    number = _order(app, budi, size_id, qty=1)
    budi.post("/keranjang/tambah", data={"product_size_id": size_id, "quantity": 1, "next": "/produk"})
    budi.post("/akun/alamat/tambah", data={"label": "Rumah", "recipient_name": "Budi", "recipient_phone": "0812-1111-2222",
                                          "address": "Jl. Engku Putri No. 1, Batam"})
    with app.app_context():
        product_id = db.session.execute(db.text("select product_id from product_sizes where id=:i"), {"i": size_id}).scalar()
        db.session.add(WishlistItem(user_id=ids["budi"], product_id=product_id))
        db.session.commit()

    page = admin.get(f"/admin/user/{ids['budi']}/hapus").get_data(as_text=True)
    assert "Hapus akun?" in page and "1 pesanan" in page
    admin.post(f"/admin/user/{ids['budi']}/hapus")

    u = _get(app, User, id=ids["budi"])
    assert u.email == f"deleted-{ids['budi']}@deleted.invalid" and u.name == "Akun dihapus"
    assert u.phone is None and u.address is None and not u.is_active and not u.check_password("password-uji-123")
    with app.app_context():
        for model in (Cart, Address, WishlistItem):
            assert db.session.scalar(db.select(db.func.count()).select_from(model).filter_by(user_id=ids["budi"])) == 0
        assert db.session.scalar(db.select(db.func.count(CartItem.id))) == 0
    assert _get(app, Order, order_number=number).user_id == ids["budi"]  # pesanan tetap
    log = _events(app, "user_deleted")
    assert log == [{"target_user_id": ids["budi"], "target_role": "customer"}]  # tanpa data pribadi

    # akun terhapus tidak tampil & tidak bisa diaksi lagi
    html = admin.get("/admin/user").get_data(as_text=True)
    assert "deleted.invalid" not in html and "1 akun dihapus" in html
    assert admin.post(f"/admin/user/{ids['budi']}/aktifkan").status_code == 404
    assert admin.get(f"/admin/user/{ids['budi']}/hapus").status_code == 404


def _second_admin(app):
    with app.app_context():
        other = User(email="admin2@contoh.test", name="Admin Dua", role="admin")
        other.set_password("password-uji-123")
        db.session.add(other)
        db.session.commit()
        return other.id


def test_admin_lain_tidak_bisa_dinonaktifkan_atau_dihapus_dari_web(shop):  # noqa: F811
    app, ids, _ = shop
    other = _second_admin(app)
    admin = _client(app, ids["admin"])
    html = admin.get("/admin/user?status=admin").get_data(as_text=True)
    assert "via CLI server" in html and f"/admin/user/{other}/nonaktifkan" not in html

    for path in ("nonaktifkan", "aktifkan", "hapus"):
        assert admin.post(f"/admin/user/{other}/{path}").status_code == 403
    assert "Gunakan CLI di server" in admin.get(f"/admin/user/{other}/hapus").get_data(as_text=True)
    u = _get(app, User, id=other)
    assert u.is_active and u.email == "admin2@contoh.test"
    rejected = [e for e in _events(app, "user_action_rejected") if e.get("reason") == "target_admin"]
    assert len(rejected) == 3

    # buka kunci sesama admin tetap boleh
    with app.app_context():
        db.session.get(User, other).locked_until = now_utc() + timedelta(minutes=15)
        db.session.commit()
    admin.post(f"/admin/user/{other}/buka-kunci")
    assert _get(app, User, id=other).locked_until is None


def test_cli_nonaktifkan_admin(shop):  # noqa: F811
    app, ids, _ = shop
    runner = app.test_cli_runner()
    # satu-satunya admin aktif tidak boleh dinonaktifkan
    result = runner.invoke(args=["nonaktifkan-admin", "admin@contoh.test"])
    assert result.exit_code != 0 and "satu-satunya admin" in result.output
    assert runner.invoke(args=["nonaktifkan-admin", "budi@contoh.test"]).exit_code != 0  # bukan admin

    other = _second_admin(app)
    result = runner.invoke(args=["nonaktifkan-admin", "ADMIN2@contoh.test"])
    assert result.exit_code == 0 and not _get(app, User, id=other).is_active
    assert runner.invoke(args=["aktifkan-admin", "admin2@contoh.test"]).exit_code == 0
    assert _get(app, User, id=other).is_active
    assert {"target_user_id": other, "target_role": "admin", "via": "cli"} in _events(app, "user_deactivated")
