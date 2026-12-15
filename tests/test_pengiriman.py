"""Pengiriman #62: pilih kurir + ongkir (dihitung server) di checkout, no. resi saat dikirim."""
from decimal import Decimal

import midtrans_gateway as gw
from extensions import db
from models import AuditLog, Order, Payment
from tests.test_checkout import ADDRESS, _client, _get, _jpeg, _order, _upload, shop  # noqa: F401


def _paid(app, ids, size_id, courier):
    budi, admin = _client(app, ids["budi"]), _client(app, ids["admin"])
    number = _order(app, budi, size_id, qty=1, extra={"courier": courier})
    _upload(budi, number, _jpeg())
    payment = _get(app, Payment, order_id=_get(app, Order, order_number=number).id)
    admin.post(f"/admin/pesanan/{number}/status", data={"next_status": "shipped"})  # belum dibayar: ditolak
    admin.post(f"/admin/pembayaran/{payment.id}/terima")
    return number


def test_ongkir_dari_server_bukan_dari_form(shop):  # noqa: F811
    app, ids, size_id = shop
    budi = _client(app, ids["budi"])
    budi.post("/keranjang/tambah", data={"product_size_id": size_id, "quantity": 1, "next": "/produk"})
    html = budi.get("/checkout").get_data(as_text=True)
    assert "JNE Reguler" in html and "Gratis" in html and "js/ongkir.js" in html

    # nilai ongkir/total dari browser diabaikan
    number = _order(app, budi, size_id, qty=1, extra={"courier": "jne_reg", "shipping_cost": "0", "total_amount": "1"})
    order = _get(app, Order, order_number=number)
    assert order.courier == "jne_reg" and order.shipping_cost == Decimal("18000")
    # keranjang berisi 2 pasang (1 dari GET checkout di atas + 1 dari _order)
    assert order.subtotal == Decimal("3000000") and order.total_amount == Decimal("3018000")
    assert "Rp 18.000" in budi.get(f"/pesanan/{number}/bayar").get_data(as_text=True)

    with app.app_context():
        log = db.session.execute(db.select(AuditLog).filter_by(event="order_created")).scalars().all()[-1]
        assert log.detail["courier"] == "jne_reg" and log.detail["shipping_cost"] == "18000.00"


def test_kurir_aneh_atau_kosong_ditolak(shop):  # noqa: F811
    app, ids, size_id = shop
    budi = _client(app, ids["budi"])
    budi.post("/keranjang/tambah", data={"product_size_id": size_id, "quantity": 1, "next": "/produk"})
    for bad in ("gojek", "' OR 1=1--", ""):
        page = budi.post("/checkout", data={**ADDRESS, "courier": bad})
        assert page.status_code == 200 and "/bayar" not in page.headers.get("Location", "")
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(Order.id))) == 0


def test_midtrans_item_ongkir_sama_dengan_gross(shop):  # noqa: F811
    app, ids, size_id = shop
    number = _order(app, _client(app, ids["budi"]), size_id, qty=2, extra={"courier": "jnt_ez"})
    with app.app_context():
        order = db.session.execute(db.select(Order).filter_by(order_number=number)).scalar_one()
        params = gw.build_params(order)
    items = params["item_details"]
    assert {"id": "ONGKIR", "price": 16000, "quantity": 1, "name": "Ongkos kirim"} in items
    assert sum(i["price"] * i["quantity"] for i in items) == params["transaction_details"]["gross_amount"] == 3_016_000


def test_resi_wajib_untuk_ekspedisi(shop):  # noqa: F811
    app, ids, size_id = shop
    admin = _client(app, ids["admin"])
    number = _paid(app, ids, size_id, "sicepat_reg")
    assert "No. resi SiCepat REG" in admin.get(f"/admin/pesanan/{number}").get_data(as_text=True)

    for bad in ("", "abc", "RESI<script>", "x" * 40):
        admin.post(f"/admin/pesanan/{number}/status", data={"next_status": "shipped", "tracking_number": bad})
        assert _get(app, Order, order_number=number).status == "paid"

    admin.post(f"/admin/pesanan/{number}/status", data={"next_status": "shipped", "tracking_number": " 0021 2345 6789-ab "})
    order = _get(app, Order, order_number=number)
    assert order.status == "shipped" and order.tracking_number == "002123456789-AB"
    with app.app_context():
        log = db.session.execute(db.select(AuditLog).filter_by(event="order_status_changed")).scalars().all()[-1]
        assert log.detail["tracking_number"] == "002123456789-AB" and log.detail["courier"] == "sicepat_reg"

    budi, sari = _client(app, ids["budi"]), _client(app, ids["sari"])
    assert "002123456789-AB" in budi.get(f"/pesanan/{number}").get_data(as_text=True)
    assert "002123456789-AB" in budi.get("/pesanan?status=dikirim").get_data(as_text=True)
    assert sari.get(f"/pesanan/{number}").status_code == 404


def test_kurir_toko_tanpa_resi(shop):  # noqa: F811
    app, ids, size_id = shop
    admin = _client(app, ids["admin"])
    number = _paid(app, ids, size_id, "store")
    admin.post(f"/admin/pesanan/{number}/status", data={"next_status": "shipped"})
    order = _get(app, Order, order_number=number)
    assert order.status == "shipped" and order.tracking_number is None and order.shipping_cost == 0
    assert "Diantar kurir toko" in _client(app, ids["budi"]).get(f"/pesanan/{number}").get_data(as_text=True)


def test_pesanan_lama_tanpa_kurir_tetap_tampil(shop):  # noqa: F811
    app, ids, size_id = shop
    number = _order(app, _client(app, ids["budi"]), size_id, qty=1)
    with app.app_context():
        order = db.session.execute(db.select(Order).filter_by(order_number=number)).scalar_one()
        order.courier = None  # seperti pesanan sebelum #62
        db.session.commit()
    assert _client(app, ids["budi"]).get(f"/pesanan/{number}").status_code == 200
    assert _client(app, ids["budi"]).get(f"/pesanan/{number}/bayar").status_code == 200
    html = _client(app, ids["admin"]).get(f"/admin/pesanan/{number}").get_data(as_text=True)
    assert "pesanan lama" in html
