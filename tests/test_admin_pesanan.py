"""Kelola pesanan admin 4.02–4.03 (#58). Memakai aplikasi SQLite dari test_checkout."""
from sqlalchemy import event

from extensions import db
from models import AuditLog, Order, Payment, ProductSize
from tests.test_checkout import _client, _get, _jpeg, _order, _upload, shop  # noqa: F401


def _paid(app, ids, size_id, qty=1):
    """Pesanan budi yang sudah diterima admin (status paid)."""
    budi, admin = _client(app, ids["budi"]), _client(app, ids["admin"])
    number = _order(app, budi, size_id, qty=qty)
    _upload(budi, number, _jpeg())
    payment = _get(app, Payment, order_id=_get(app, Order, order_number=number).id)
    admin.post(f"/admin/pembayaran/{payment.id}/terima")
    assert _get(app, Order, order_number=number).status == "paid"
    return number


def _events(app, name):
    with app.app_context():
        return db.session.execute(db.select(AuditLog).filter_by(event=name)).scalars().all()


def test_customer_dan_tamu_ditolak(shop):  # noqa: F811
    app, ids, size_id = shop
    number = _order(app, _client(app, ids["budi"]), size_id, qty=1)
    budi = _client(app, ids["budi"])
    assert budi.get("/admin/pesanan").status_code == 403
    assert budi.get(f"/admin/pesanan/{number}").status_code == 403
    assert budi.post(f"/admin/pesanan/{number}/status", data={"next_status": "shipped"}).status_code == 403
    assert budi.post(f"/admin/pesanan/{number}/batal", data={"reason": "coba batal"}).status_code == 403
    assert _events(app, "access_denied")
    assert "/login" in _client(app).get("/admin/pesanan").headers["Location"]


def test_daftar_tab_cari_dan_parameter_aneh(shop):  # noqa: F811
    app, ids, size_id = shop
    admin = _client(app, ids["admin"])
    a = _order(app, _client(app, ids["budi"]), size_id, qty=1)
    b = _order(app, _client(app, ids["sari"]), size_id, qty=1)

    html = admin.get("/admin/pesanan").get_data(as_text=True)
    assert a in html and b in html and "2 pesanan" in html
    assert b not in admin.get("/admin/pesanan?q=budi@").get_data(as_text=True)
    assert a in admin.get(f"/admin/pesanan?q={a.lower()}").get_data(as_text=True)
    assert a not in admin.get("/admin/pesanan?status=dibayar").get_data(as_text=True)
    # LIKE wildcard di-escape: "%" tidak mencocokkan semua baris
    assert "Tidak ada pesanan yang cocok" in admin.get("/admin/pesanan?q=%25").get_data(as_text=True)
    for url in ("/admin/pesanan?status=%27%20OR%201%3D1--", "/admin/pesanan?page=-3", "/admin/pesanan?page=999",
                "/admin/pesanan?q=" + "x" * 500):
        assert admin.get(url).status_code == 200
    assert admin.get("/admin/pesanan/PRN-ZZZZZZ").status_code == 404


def test_daftar_tanpa_n_plus_1(shop):  # noqa: F811
    app, ids, size_id = shop
    with app.app_context():
        db.session.get(ProductSize, size_id).stock = 50
        db.session.commit()
    for _ in range(6):
        _order(app, _client(app, ids["budi"]), size_id, qty=1)
    admin = _client(app, ids["admin"])
    queries = []
    with app.app_context():
        listener = lambda *a: queries.append(1)  # noqa: E731
        event.listen(db.engine, "before_cursor_execute", listener)
        try:
            assert admin.get("/admin/pesanan").status_code == 200
        finally:
            event.remove(db.engine, "before_cursor_execute", listener)
    assert len(queries) <= 10


def test_alur_maju_satu_langkah(shop):  # noqa: F811
    app, ids, size_id = shop
    admin = _client(app, ids["admin"])
    number = _paid(app, ids, size_id)

    assert "baris kuning" in admin.get("/admin/pesanan").get_data(as_text=True).lower()
    # lompat paid -> completed ditolak
    admin.post(f"/admin/pesanan/{number}/status", data={"next_status": "completed"})
    assert _get(app, Order, order_number=number).status == "paid"
    assert _events(app, "order_status_rejected")

    admin.post(f"/admin/pesanan/{number}/status", data={"next_status": "shipped"})
    order = _get(app, Order, order_number=number)
    assert order.status == "shipped" and order.shipped_at is not None
    # kirim ulang (klik ganda) tidak mengubah apa pun
    admin.post(f"/admin/pesanan/{number}/status", data={"next_status": "shipped"})
    # mundur & status liar ditolak
    for bad in ("paid", "cancelled", "pending_payment", "x" * 40):
        admin.post(f"/admin/pesanan/{number}/status", data={"next_status": bad})
        assert _get(app, Order, order_number=number).status == "shipped"

    admin.post(f"/admin/pesanan/{number}/status", data={"next_status": "completed"})
    order = _get(app, Order, order_number=number)
    assert order.status == "completed" and order.completed_at is not None
    changed = _events(app, "order_status_changed")
    assert [(e.detail["status_from"], e.detail["status_to"]) for e in changed] == [("paid", "shipped"), ("shipped", "completed")]

    html = admin.get(f"/admin/pesanan/{number}").get_data(as_text=True)
    assert "Status akhir" in html and "Dibayar (diverifikasi)" in html and 'id="batalkan"' not in html
    # pesanan selesai tidak bisa dibatalkan
    admin.post(f"/admin/pesanan/{number}/batal", data={"reason": "coba batal setelah selesai"})
    assert _get(app, Order, order_number=number).status == "completed"


def test_belum_dibayar_tidak_bisa_dikirim(shop):  # noqa: F811
    app, ids, size_id = shop
    admin = _client(app, ids["admin"])
    number = _order(app, _client(app, ids["budi"]), size_id, qty=1)
    admin.post(f"/admin/pesanan/{number}/status", data={"next_status": "shipped"})
    assert _get(app, Order, order_number=number).status == "pending_payment"
    assert admin.post(f"/admin/pesanan/{number}/status", data={}).status_code == 400


def test_batal_kembalikan_stok_dan_alasan_wajib(shop):  # noqa: F811
    app, ids, size_id = shop
    admin = _client(app, ids["admin"])
    number = _paid(app, ids, size_id, qty=2)
    assert _get(app, ProductSize, id=size_id).stock == 1

    admin.post(f"/admin/pesanan/{number}/batal", data={"reason": "  "})
    assert _get(app, Order, order_number=number).status == "paid"

    page = admin.post(f"/admin/pesanan/{number}/batal", data={"reason": "Stok fisik rusak"}, follow_redirects=True)
    assert "dikembalikan manual" in page.get_data(as_text=True)
    order = _get(app, Order, order_number=number)
    assert order.status == "cancelled" and order.cancel_reason == "Stok fisik rusak"
    assert _get(app, ProductSize, id=size_id).stock == 3
    assert _events(app, "order_cancelled")[0].detail["by"] == "admin"

    # batal dua kali tidak menambah stok lagi
    admin.post(f"/admin/pesanan/{number}/batal", data={"reason": "Stok fisik rusak"})
    assert _get(app, ProductSize, id=size_id).stock == 3


def test_batal_saat_menunggu_verifikasi_keluar_dari_antrean(shop):  # noqa: F811
    app, ids, size_id = shop
    admin, budi = _client(app, ids["admin"]), _client(app, ids["budi"])
    number = _order(app, budi, size_id, qty=1)
    _upload(budi, number, _jpeg())
    assert _get(app, Order, order_number=number).status == "awaiting_verification"

    admin.post(f"/admin/pesanan/{number}/batal", data={"reason": "Customer minta batal"}, follow_redirects=True)
    order = _get(app, Order, order_number=number)
    payment = _get(app, Payment, order_id=order.id)
    assert order.status == "cancelled" and payment.status == "rejected"
    assert number not in admin.get("/admin/pembayaran").get_data(as_text=True)


def test_detail_dan_teks_dari_user_di_escape(shop):  # noqa: F811
    app, ids, size_id = shop
    admin = _client(app, ids["admin"])
    budi = _client(app, ids["budi"])
    budi.post("/keranjang/tambah", data={"product_size_id": size_id, "quantity": 1, "next": "/produk"})
    response = budi.post("/checkout", data={"recipient_name": "<script>alert(1)</script>", "recipient_phone": "0812-3456-7890",
                                            "shipping_address": "Jl. <b>Uji</b> No. 1, Batam", "method": "bank_transfer",
                                            "courier": "store"})
    number = response.headers["Location"].split("/")[2]
    html = admin.get(f"/admin/pesanan/{number}").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html
    assert "Sepatu Uji" in html and "Pesanan dibuat" in html
