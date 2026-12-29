"""Checkout, bukti bayar, verifikasi admin (#37).

Memakai aplikasi terpisah dengan SQLite di memori (bukan database dev), karena uji ini menulis data.
Uji kunci baris (dua checkout bersamaan) butuh PostgreSQL dan dicek manual (lihat catatan PR).
"""
import io
import os

import pytest
from PIL import Image
from sqlalchemy.pool import StaticPool

from app import create_app
from extensions import db
from models import Brand, Cart, CartItem, Order, Payment, Product, ProductColor, ProductSize, User


@pytest.fixture()
def shop(tmp_path):
    app = create_app({
        "TESTING": True,
        "WTF_CSRF_ENABLED": False,
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "SQLALCHEMY_ENGINE_OPTIONS": {"poolclass": StaticPool, "connect_args": {"check_same_thread": False}},
        "PAYMENT_UPLOAD_DIR": str(tmp_path / "bukti"),
        "REVIEW_UPLOAD_DIR": str(tmp_path / "ulasan"),
    })
    with app.app_context():
        db.create_all()
        brand = Brand(name="Merek", slug="merek")
        product = Product(brand=brand, name="Sepatu Uji", slug="sepatu-uji", price=1_500_000,
                          colors=[ProductColor(color="black")], sizes=[ProductSize(size="42", stock=3)])
        users = [User(email=f"{n}@contoh.test", name=n, role=r) for n, r in
                 [("budi", "customer"), ("sari", "customer"), ("admin", "admin")]]
        for u in users:
            u.set_password("password-uji-123")
        db.session.add_all([product, *users])
        db.session.commit()
        ids = {u.name: u.id for u in users}
        size_id = product.sizes[0].id
    yield app, ids, size_id
    with app.app_context():
        db.drop_all()


def _client(app, user_id=None):
    client = app.test_client()
    if user_id:
        with client.session_transaction() as s:
            s["user_id"] = user_id
    return client


def _jpeg(exif=False, size=(400, 300)):
    buf = io.BytesIO()
    kwargs = {}
    if exif:
        data = Image.Exif()
        data[0x010F] = "KameraRahasia"
        kwargs["exif"] = data.tobytes()
    Image.new("RGB", size, (200, 30, 30)).save(buf, "JPEG", **kwargs)
    return buf.getvalue()


ADDRESS = {"recipient_name": "Budi", "recipient_phone": "0812-3456-7890",
           "shipping_address": "Jl. Ahmad Yani No. 1, Batam", "method": "bank_transfer", "courier": "store"}


def _order(app, client, size_id, qty=2, extra=None):
    client.post("/keranjang/tambah", data={"product_size_id": size_id, "quantity": qty, "next": "/produk"})
    response = client.post("/checkout", data={**ADDRESS, **(extra or {})})
    assert "/bayar" in response.headers["Location"], response.headers["Location"]
    return response.headers["Location"].split("/")[2]


def _upload(client, number, data, name="bukti.jpg"):
    return client.post(f"/pesanan/{number}/bayar", data={"proof": (io.BytesIO(data), name)},
                       content_type="multipart/form-data")


def _get(app, model, **kw):
    with app.app_context():
        return db.session.execute(db.select(model).filter_by(**kw)).scalar_one()


def test_checkout_hitung_ulang_dan_kurangi_stok(shop):
    app, ids, size_id = shop
    budi = _client(app, ids["budi"])
    number = _order(app, budi, size_id, extra={"total_amount": "1", "unit_price": "1"})  # nilai palsu diabaikan
    with app.app_context():
        order = db.session.execute(db.select(Order).filter_by(order_number=number)).scalar_one()
        assert order.status == "pending_payment"
        assert order.total_amount == 3_000_000
        assert order.items[0].product_name == "Sepatu Uji" and order.items[0].quantity == 2
        assert db.session.get(ProductSize, size_id).stock == 1
        assert db.session.scalar(db.select(db.func.count(CartItem.id))) == 0
    assert number.startswith("PRN-") and len(number) == 10


def test_checkout_melebihi_stok_ditolak(shop):
    app, ids, size_id = shop
    budi = _client(app, ids["budi"])
    budi.post("/keranjang/tambah", data={"product_size_id": size_id, "quantity": 2, "next": "/produk"})
    with app.app_context():
        db.session.get(ProductSize, size_id).stock = 1
        db.session.commit()
    response = budi.post("/checkout", data=ADDRESS)
    assert response.headers["Location"].endswith("/keranjang")
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(Order.id))) == 0
        assert db.session.get(ProductSize, size_id).stock == 1


def test_keranjang_kosong_dan_tamu(shop):
    app, ids, _ = shop
    assert _client(app, ids["budi"]).get("/checkout").headers["Location"].endswith("/keranjang")
    assert "/login" in _client(app).get("/checkout").headers["Location"]


def test_admin_tidak_bisa_checkout(shop):
    app, ids, _ = shop
    assert _client(app, ids["admin"]).post("/checkout", data=ADDRESS).status_code == 403


def test_pesanan_orang_lain_404(shop):
    app, ids, size_id = shop
    number = _order(app, _client(app, ids["budi"]), size_id)
    sari = _client(app, ids["sari"])
    assert sari.get(f"/pesanan/{number}/bayar").status_code == 404
    assert _upload(sari, number, _jpeg()).status_code == 404
    assert sari.post(f"/pesanan/{number}/batal").status_code == 404


@pytest.mark.parametrize("data,name", [
    (b"<?php system($_GET['c']); ?>", "shell.jpg"),
    (b"GIF89a" + b"\x00" * 100, "gambar.png"),
    (b"", "kosong.jpg"),
    (b"\xff\xd8" + os.urandom(2 * 1024 * 1024), "besar.jpg"),
])
def test_file_palsu_ditolak(shop, data, name):
    app, ids, size_id = shop
    budi = _client(app, ids["budi"])
    number = _order(app, budi, size_id)
    _upload(budi, number, data, name)
    order = _get(app, Order, order_number=number)
    assert order.status == "pending_payment"
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(Payment.id))) == 0
    assert not os.listdir(app.config["PAYMENT_UPLOAD_DIR"]) if os.path.isdir(app.config["PAYMENT_UPLOAD_DIR"]) else True


def test_alur_lengkap_upload_tolak_upload_ulang_terima(shop):
    app, ids, size_id = shop
    budi, admin, sari = _client(app, ids["budi"]), _client(app, ids["admin"]), _client(app, ids["sari"])
    number = _order(app, budi, size_id)

    # Upload: EXIF & data tersembunyi di belakang gambar dibuang, nama acak
    _upload(budi, number, _jpeg(exif=True) + b"<?php echo 1; ?>", "../../etc/passwd.jpg")
    payment = _get(app, Payment, status="pending")
    assert payment.proof_mime == "image/jpeg" and payment.proof_original_name == "etc_passwd.jpg"
    path = os.path.join(app.config["PAYMENT_UPLOAD_DIR"], payment.proof_filename)
    stored = open(path, "rb").read()
    assert b"<?php" not in stored and b"KameraRahasia" not in stored
    assert _get(app, Order, order_number=number).status == "awaiting_verification"

    # Bukti hanya untuk admin
    assert budi.get(f"/admin/pembayaran/{payment.id}/bukti").status_code == 403
    assert "/login" in _client(app).get(f"/admin/pembayaran/{payment.id}/bukti").headers["Location"]
    proof = admin.get(f"/admin/pembayaran/{payment.id}/bukti")
    assert proof.status_code == 200 and proof.mimetype == "image/jpeg"
    assert "no-store" in proof.headers["Cache-Control"]
    assert number in admin.get("/admin/pembayaran").get_data(as_text=True)

    # Tolak -> customer upload ulang (file lama dihapus)
    assert admin.post(f"/admin/pembayaran/{payment.id}/tolak", data={"reason": "x"}).status_code == 302
    assert _get(app, Payment, id=payment.id).status == "pending"  # alasan terlalu pendek, belum diputuskan
    admin.post(f"/admin/pembayaran/{payment.id}/tolak", data={"reason": "Nominal tidak sesuai"})
    assert _get(app, Order, order_number=number).status == "pending_payment"
    assert "Nominal tidak sesuai" in budi.get(f"/pesanan/{number}/bayar").get_data(as_text=True)
    buf = io.BytesIO()
    Image.new("RGB", (200, 200)).save(buf, "PNG")
    _upload(budi, number, buf.getvalue(), "ulang.png")
    payment2 = _get(app, Payment, id=payment.id)
    assert payment2.status == "pending" and payment2.proof_mime == "image/png" and not os.path.exists(path)

    # Terima (sekali saja)
    admin.post(f"/admin/pembayaran/{payment.id}/terima")
    admin.post(f"/admin/pembayaran/{payment.id}/terima")
    final = _get(app, Payment, id=payment.id)
    order = _get(app, Order, order_number=number)
    assert final.status == "verified" and final.verified_by == ids["admin"]
    assert order.status == "paid" and order.paid_at is not None

    # Sudah dibayar: tidak bisa upload / batal; customer lain tetap 404
    _upload(budi, number, _jpeg())
    budi.post(f"/pesanan/{number}/batal")
    assert _get(app, Order, order_number=number).status == "paid"
    assert sari.get(f"/pesanan/{number}/bayar").status_code == 404


def test_batal_mengembalikan_stok(shop):
    app, ids, size_id = shop
    budi = _client(app, ids["budi"])
    number = _order(app, budi, size_id, qty=3)
    with app.app_context():
        assert db.session.get(ProductSize, size_id).stock == 0
    budi.post(f"/pesanan/{number}/batal")
    with app.app_context():
        assert db.session.get(ProductSize, size_id).stock == 3
    assert _get(app, Order, order_number=number).status == "cancelled"


def test_csrf_wajib(shop, tmp_path):
    app, ids, size_id = shop
    app.config["WTF_CSRF_ENABLED"] = True
    try:
        client = _client(app, ids["budi"])
        assert client.post("/checkout", data=ADDRESS).status_code == 400
        assert client.post("/admin/pembayaran/1/terima").status_code in (400, 403)
    finally:
        app.config["WTF_CSRF_ENABLED"] = False
