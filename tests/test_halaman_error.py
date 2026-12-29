"""Halaman error #72: 404/403/400/405/500 tanpa detail teknis, header keamanan tetap, 500 punya kode kejadian."""
import re

from extensions import db
from models import AuditLog
from tests.test_checkout import _client, shop  # noqa: F401


def test_404_dan_header_keamanan(shop):  # noqa: F811
    app, ids, _ = shop
    response = _client(app).get("/tidak-ada-halaman-ini")
    html = response.get_data(as_text=True)
    assert response.status_code == 404 and "Halaman tidak ditemukan" in html and "Kembali ke beranda" in html
    assert "Not Found" not in html and "werkzeug" not in html.lower()
    assert "default-src 'self'" in response.headers["Content-Security-Policy"]
    assert response.headers["X-Frame-Options"] == "DENY"
    assert _client(app).get("/produk/sepatu-yang-tidak-ada").status_code == 404


def test_403_customer_ke_admin(shop):  # noqa: F811
    app, ids, _ = shop
    response = _client(app, ids["budi"]).get("/admin/")
    assert response.status_code == 403 and "Akses ditolak" in response.get_data(as_text=True)


def test_400_csrf_dan_405(shop):  # noqa: F811
    app, ids, _ = shop
    app.config["WTF_CSRF_ENABLED"] = True
    try:
        response = _client(app, ids["budi"]).post("/keranjang/tambah", data={"product_size_id": "1", "quantity": "1"})
        assert response.status_code == 400 and "Formulir kedaluwarsa" in response.get_data(as_text=True)
        assert "CSRF" not in response.get_data(as_text=True)
    finally:
        app.config["WTF_CSRF_ENABLED"] = False
    response = _client(app).post("/produk")
    assert response.status_code == 405 and "tidak bisa dibuka dengan cara itu" in response.get_data(as_text=True)


def test_500_kode_kejadian_tanpa_traceback(shop, caplog):  # noqa: F811
    app, ids, _ = shop

    @app.route("/_uji-500")
    def boom():
        raise RuntimeError("rahasia: password=hunter2 di /srv/app.py")

    app.config["PROPAGATE_EXCEPTIONS"] = False  # perilaku produksi (TESTING biasanya meneruskan exception)
    with caplog.at_level("ERROR", logger="ecommerce.errors"):
        response = _client(app).get("/_uji-500")
    html = response.get_data(as_text=True)
    assert response.status_code == 500 and "Ada yang salah di server kami" in html
    assert "hunter2" not in html and "RuntimeError" not in html and "Traceback" not in html
    code = re.search(r"[0-9A-F]{4}-[0-9A-F]{4}", html).group(0)

    assert any(code in r.getMessage() and r.exc_info for r in caplog.records)  # traceback hanya di log server
    with app.app_context():
        detail = db.session.execute(db.select(AuditLog).filter_by(event="server_error")).scalar_one().detail
    assert detail == {"incident": code, "path": "/_uji-500", "method": "GET", "error": "RuntimeError"}
