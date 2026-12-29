"""Tombol "Pesanan diterima" #66: customer menandai shipped -> completed."""
from extensions import db
from models import AuditLog, Order, Payment
from tests.test_checkout import _client, _get, _jpeg, _order, _upload, shop  # noqa: F401


def _shipped(app, ids, size_id):
    budi, admin = _client(app, ids["budi"]), _client(app, ids["admin"])
    number = _order(app, budi, size_id, qty=1)
    _upload(budi, number, _jpeg())
    payment = _get(app, Payment, order_id=_get(app, Order, order_number=number).id)
    admin.post(f"/admin/pembayaran/{payment.id}/terima")
    admin.post(f"/admin/pesanan/{number}/status", data={"next_status": "shipped"})
    assert _get(app, Order, order_number=number).status == "shipped"
    return number


def test_hanya_saat_dikirim(shop):  # noqa: F811
    app, ids, size_id = shop
    budi = _client(app, ids["budi"])
    number = _order(app, budi, size_id, qty=1)
    assert "Pesanan diterima" not in budi.get(f"/pesanan/{number}").get_data(as_text=True)
    budi.post(f"/pesanan/{number}/diterima")
    assert _get(app, Order, order_number=number).status == "pending_payment"


def test_diterima_jadi_selesai_sekali_saja(shop):  # noqa: F811
    app, ids, size_id = shop
    budi = _client(app, ids["budi"])
    number = _shipped(app, ids, size_id)
    assert "Pesanan diterima" in budi.get(f"/pesanan/{number}").get_data(as_text=True)
    assert "Pesanan diterima" in budi.get("/pesanan?status=dikirim").get_data(as_text=True)

    response = budi.post(f"/pesanan/{number}/diterima", data={"dari": "daftar"})
    assert response.headers["Location"].endswith("/pesanan?status=selesai")
    order = _get(app, Order, order_number=number)
    assert order.status == "completed" and order.completed_at is not None

    budi.post(f"/pesanan/{number}/diterima")  # klik ganda: tidak mengubah apa pun
    with app.app_context():
        events = db.session.execute(db.select(AuditLog).filter_by(event="order_status_changed")).scalars().all()
    mine = [e.detail for e in events if e.detail.get("by") == "customer"]
    assert mine == [{"order_number": number, "status_from": "shipped", "status_to": "completed", "by": "customer"}]
    # admin tidak bisa memajukan lagi
    _client(app, ids["admin"]).post(f"/admin/pesanan/{number}/status", data={"next_status": "completed"})
    assert _get(app, Order, order_number=number).completed_at == order.completed_at


def test_orang_lain_tamu_admin(shop):  # noqa: F811
    app, ids, size_id = shop
    number = _shipped(app, ids, size_id)
    assert _client(app, ids["sari"]).post(f"/pesanan/{number}/diterima").status_code == 404
    assert "/login" in _client(app).post(f"/pesanan/{number}/diterima").headers["Location"]
    assert _client(app, ids["admin"]).post(f"/pesanan/{number}/diterima").status_code == 403
    assert _get(app, Order, order_number=number).status == "shipped"
    with app.app_context():
        assert db.session.execute(db.select(AuditLog).filter_by(event="access_denied")).first()
