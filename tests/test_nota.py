"""Nota pesanan cetak A4 #75: hanya pesanan lunas, milik sendiri (customer) atau semua (admin)."""
from extensions import db
from models import Order, OrderItem, Payment, Product
from tests.test_checkout import _client, _get, _jpeg, _order, _upload, shop  # noqa: F401


def _paid(app, ids, size_id):
    budi, admin = _client(app, ids["budi"]), _client(app, ids["admin"])
    number = _order(app, budi, size_id, qty=2)
    _upload(budi, number, _jpeg())
    payment = _get(app, Payment, order_id=_get(app, Order, order_number=number).id)
    admin.post(f"/admin/pembayaran/{payment.id}/terima")
    assert _get(app, Order, order_number=number).status == "paid"
    return number


def test_belum_lunas_404(shop):  # noqa: F811
    app, ids, size_id = shop
    budi = _client(app, ids["budi"])
    number = _order(app, budi, size_id, qty=1)
    assert budi.get(f"/pesanan/{number}/nota").status_code == 404
    assert _client(app, ids["admin"]).get(f"/admin/pesanan/{number}/nota").status_code == 404
    assert "Cetak nota" not in budi.get(f"/pesanan/{number}").get_data(as_text=True)


def test_nota_customer_snapshot_dan_header(shop):  # noqa: F811
    app, ids, size_id = shop
    number = _paid(app, ids, size_id)
    budi = _client(app, ids["budi"])
    assert "Cetak nota" in budi.get(f"/pesanan/{number}").get_data(as_text=True)

    with app.app_context():  # harga & nama produk diubah setelah checkout
        item = db.session.execute(db.select(OrderItem).join(Order).filter(Order.order_number == number)).scalar_one()
        old_name, old_price = item.product_name, item.unit_price
        product = db.session.get(Product, item.product_size.product_id)
        product.name, product.price = "Nama Baru", 1
        db.session.commit()

    response = budi.get(f"/pesanan/{number}/nota")
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "private, no-store"
    assert "Nota pesanan" in html and number in html
    assert old_name in html and "Nama Baru" not in html
    assert ("Rp " + f"{old_price:,.0f}".replace(",", ".")) in html
    assert "Transfer bank" in html and "Terverifikasi" in html
    assert "<script>" not in html and "onclick" not in html  # CSP: tombol cetak lewat js/cetak.js


def test_idor_tamu_admin(shop):  # noqa: F811
    app, ids, size_id = shop
    number = _paid(app, ids, size_id)
    assert _client(app, ids["sari"]).get(f"/pesanan/{number}/nota").status_code == 404
    assert "/login" in _client(app).get(f"/pesanan/{number}/nota").headers["Location"]
    assert _client(app, ids["admin"]).get(f"/pesanan/{number}/nota").status_code == 302  # admin pakai route admin
    assert _client(app, ids["sari"]).get(f"/admin/pesanan/{number}/nota").status_code == 403
    assert _client(app).get("/pesanan/PRN-TIDAKADA/nota").status_code == 302


def test_nota_admin(shop):  # noqa: F811
    app, ids, size_id = shop
    number = _paid(app, ids, size_id)
    admin = _client(app, ids["admin"])
    assert "Cetak nota" in admin.get(f"/admin/pesanan/{number}").get_data(as_text=True)
    response = admin.get(f"/admin/pesanan/{number}/nota")
    assert response.status_code == 200 and number in response.get_data(as_text=True)
    assert response.headers["Cache-Control"] == "private, no-store"
    assert admin.get("/admin/pesanan/PRN-TIDAKADA/nota").status_code == 404


def test_kop_toko_dari_config(shop):  # noqa: F811
    app, ids, size_id = shop
    number = _paid(app, ids, size_id)
    app.config.update(STORE_PHONE="+62 812-1111-2222", STORE_SITE="pururuna.test")
    html = _client(app, ids["budi"]).get(f"/pesanan/{number}/nota").get_data(as_text=True)
    assert "+62 812-1111-2222 · pururuna.test" in html
    assert "Jl. Ahmad Yani" in html
