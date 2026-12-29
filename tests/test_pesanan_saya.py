"""Pesanan saya 3.06 + Detail pesanan 3.07 (#56). Memakai aplikasi SQLite dari test_checkout."""
import io
import re

from sqlalchemy import event

from extensions import db
from models import Order
from tests.test_checkout import ADDRESS, _client, _get, _jpeg, _order, _upload, shop  # noqa: F401


def test_tamu_dan_admin(shop):  # noqa: F811
    app, ids, _ = shop
    assert "/login" in _client(app).get("/pesanan").headers["Location"]
    assert _client(app, ids["admin"]).get("/pesanan").headers["Location"].endswith("/admin/")


def test_daftar_hanya_milik_sendiri_dan_tab(shop):  # noqa: F811
    app, ids, size_id = shop
    budi, sari = _client(app, ids["budi"]), _client(app, ids["sari"])
    mine = _order(app, budi, size_id, qty=1)
    other = _order(app, sari, size_id, qty=1)

    html = budi.get("/pesanan").get_data(as_text=True)
    assert mine in html and other not in html
    assert "Upload bukti bayar" in html

    assert mine in budi.get("/pesanan?status=menunggu").get_data(as_text=True)
    assert mine not in budi.get("/pesanan?status=selesai").get_data(as_text=True)
    # tab & halaman aneh diabaikan
    assert budi.get("/pesanan?status=%27%20OR%201%3D1--&page=-5").status_code == 200
    assert budi.get("/pesanan?page=999").status_code == 200


def test_detail_dan_bukti_milik_orang_lain_404(shop):  # noqa: F811
    app, ids, size_id = shop
    budi, sari = _client(app, ids["budi"]), _client(app, ids["sari"])
    number = _order(app, budi, size_id, qty=1)
    _upload(budi, number, _jpeg())

    page = budi.get(f"/pesanan/{number}")
    html = page.get_data(as_text=True)
    assert page.status_code == 200 and "Sepatu Uji" in html and "Bukti dikirim" in html
    proof = budi.get(f"/pesanan/{number}/bukti")
    assert proof.status_code == 200 and proof.mimetype == "image/jpeg"
    assert "no-store" in proof.headers["Cache-Control"]

    assert sari.get(f"/pesanan/{number}").status_code == 404
    assert sari.get(f"/pesanan/{number}/bukti").status_code == 404
    assert budi.get("/pesanan/PRN-ZZZZZZ").status_code == 404


def test_detail_snapshot_tetap_walau_produk_diubah(shop):  # noqa: F811
    app, ids, size_id = shop
    budi = _client(app, ids["budi"])
    number = _order(app, budi, size_id, qty=1)
    with app.app_context():
        from models import Product
        product = db.session.execute(db.select(Product)).scalar_one()
        product.name, product.price = "Nama Baru", 9_999_999
        db.session.commit()
    html = budi.get(f"/pesanan/{number}").get_data(as_text=True)
    assert "Sepatu Uji" in html and "9.999.999" not in html


def test_menu_akun_aktif(shop):  # noqa: F811
    app, ids, _ = shop
    html = _client(app, ids["budi"]).get("/pesanan").get_data(as_text=True)
    assert 'href="/pesanan"' in html and "segera hadir" not in html


def test_tanpa_n_plus_1(shop):  # noqa: F811
    app, ids, size_id = shop
    budi = _client(app, ids["budi"])
    for _ in range(3):
        _order(app, budi, size_id, qty=1)
        with app.app_context():
            from models import ProductSize
            db.session.get(ProductSize, size_id).stock = 3
            db.session.commit()

    count = {"n": 0}

    def hitung(*_a):
        count["n"] += 1

    with app.app_context():
        event.listen(db.engine, "before_cursor_execute", hitung)
    try:
        budi.get("/pesanan")
    finally:
        with app.app_context():
            event.remove(db.engine, "before_cursor_execute", hitung)
    assert count["n"] <= 10
