"""Pencegahan open redirect lewat parameter next (utils.local_url / redirect_local)."""
import pytest

from utils import local_url, redirect_local

BERBAHAYA = [
    "https://evil.com",
    "http://evil.com/produk",
    "//evil.com",
    "///evil.com",
    "/\\evil.com",
    "\\\\evil.com",
    "javascript:alert(1)",
    "/produk\nSet-Cookie: x=1",
    "evil.com",
    "",
    None,
    "/" + "a" * 600,
]


@pytest.mark.parametrize("target", BERBAHAYA)
def test_tujuan_berbahaya_ditolak(app, target):
    with app.test_request_context("/"):
        assert local_url(target) is None


@pytest.mark.parametrize("target", [
    "/halaman-yang-tidak-ada",       # bukan route aplikasi
    "/keranjang/1/hapus",            # route POST saja, bukan GET
    "/static/../app.py",
])
def test_bukan_route_get_ditolak(app, target):
    with app.test_request_context("/"):
        assert local_url(target) is None


@pytest.mark.parametrize("target,expected", [
    ("/", "/"),
    ("/produk", "/produk"),
    ("/produk/adidas-samba-og-putih", "/produk/adidas-samba-og-putih"),
    ("/keranjang", "/keranjang"),
    ("/wishlist", "/wishlist"),
])
def test_route_lokal_diterima(app, target, expected):
    with app.test_request_context("/"):
        assert local_url(target) == expected


def test_query_dibawa_dan_dibangun_ulang(app):
    with app.test_request_context("/"):
        url = local_url("/produk?q=nike&brand=adidas&brand=puma")
    assert url.startswith("/produk?")
    for part in ("q=nike", "brand=adidas", "brand=puma"):
        assert part in url


def test_redirect_local_pakai_fallback(app):
    with app.test_request_context("/"):
        response = redirect_local("https://evil.com", "/aman")
        assert response.status_code == 302
        assert response.headers["Location"] == "/aman"
        response = redirect_local("/produk", "/aman")
        assert response.headers["Location"] == "/produk"


def test_login_sudah_masuk_tidak_ke_situs_luar(app, client, has_db):
    if not has_db:
        pytest.skip("butuh TEST_DATABASE_URL")
    from extensions import db
    from models import User
    with app.app_context():
        # hanya customer aktif & belum dihapus (#68): akun nonaktif otomatis dikeluarkan dari sesi
        user = db.session.execute(
            db.select(User).filter_by(role="customer", is_active=True)
            .where(~User.email.endswith("@deleted.invalid")).order_by(User.id)
        ).scalars().first()
        if user is None:
            pytest.skip("butuh minimal satu customer aktif di database uji")
        user_id = user.id
    with client.session_transaction() as sess:
        sess["user_id"] = user_id
    response = client.get("/login?next=https://evil.com")
    assert response.status_code == 302
    assert "evil.com" not in response.headers["Location"]
    response = client.get("/login?next=/wishlist")
    assert response.headers["Location"].endswith("/wishlist")
