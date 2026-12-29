"""Dashboard admin hub #82 / Figma 4.01: hak akses, kartu ringkasan, banner bulan ini, 6 panel, CSP."""
from datetime import timedelta

from extensions import db
from models import Brand, Order, Payment, Product, ProductSize, User, now_utc
from tests.test_checkout import _client, _get, _jpeg, _order, _upload, shop  # noqa: F401


def test_hanya_admin(shop):  # noqa: F811
    app, ids, _ = shop
    assert "/login" in _client(app).get("/admin/").headers["Location"]
    assert _client(app, ids["budi"]).get("/admin/").status_code == 403
    response = _client(app, ids["admin"]).get("/admin/")
    assert response.status_code == 200


def test_dashboard_tampilkan_ringkasan_dan_panel(shop):  # noqa: F811
    app, ids, size_id = shop
    budi, admin = _client(app, ids["budi"]), _client(app, ids["admin"])

    # Pesanan 1: menunggu verifikasi (upload bukti bayar manual)
    waiting_num = _order(app, budi, size_id, qty=1)
    _upload(budi, waiting_num, _jpeg())

    # Pesanan 2: sudah dibayar (masuk banner bulan ini & perlu dikirim)
    paid_num = _order(app, budi, size_id, qty=2)
    _upload(budi, paid_num, _jpeg())
    paid_order = _get(app, Order, order_number=paid_num)
    paid_payment = _get(app, Payment, order_id=paid_order.id)
    admin.post(f"/admin/pembayaran/{paid_payment.id}/terima")

    # Buat 1 brand kosong, 1 produk stok 0, dan 1 user terkunci
    with app.app_context():
        empty_brand = Brand(name="Brand Kosong Uji", slug="brand-kosong-uji")
        db.session.add(empty_brand)
        db.session.flush()
        other_brand = Brand(name="Brand Stok Habis", slug="brand-stok-habis")
        db.session.add(other_brand)
        db.session.flush()
        empty_product = Product(
            brand_id=other_brand.id, name="Sepatu Habis Uji", slug="sepatu-habis-uji",
            price=100000, audience="unisex", product_type="sneakers", is_active=True,
        )
        db.session.add(empty_product)
        db.session.flush()
        db.session.add(ProductSize(product_id=empty_product.id, size="40", stock=0))
        db.session.get(User, ids["budi"]).locked_until = now_utc() + timedelta(minutes=15)
        db.session.commit()

    html = admin.get("/admin/").get_data(as_text=True)

    # Judul & banner bulan ini
    assert "Dashboard" in html
    assert "Buka laporan" in html
    assert "2 pasang" in html

    # 6 panel & tautannya
    for heading in ("Produk", "Audit Log", "Brand", "Kelola User", "Pesanan", "Verifikasi Pembayaran"):
        assert heading in html
    assert "Sepatu Habis Uji" in html
    assert "Habis" in html
    assert "Brand Kosong Uji" in html
    assert "0 produk" in html
    assert "Terkunci s.d." in html
    assert waiting_num in html
    assert paid_num in html

    # CSP ketat: tidak ada style/script inline di halaman dashboard
    assert "style=" not in html
    assert "<script>" not in html
