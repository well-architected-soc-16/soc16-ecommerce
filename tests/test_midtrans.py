"""Midtrans Snap Sandbox (#54). Panggilan ke Midtrans dipalsukan (tanpa internet, tanpa kunci asli)."""
from datetime import timedelta

import pytest

import midtrans_gateway as gw
from extensions import db
from models import Order, Payment, ProductSize, now_utc
from tests.test_checkout import ADDRESS, _client, _get, shop  # noqa: F401  (fixture shop dipakai ulang)


class FakeSnap:
    """Pengganti midtransclient.Snap: mencatat parameter & mengembalikan status yang disiapkan tes."""

    def __init__(self):
        self.created = []
        self.status_response = None      # None -> transaksi belum ada (404)
        self.fail = False
        outer = self

        class _Tx:
            def status(self, order_id):
                if outer.fail:
                    raise RuntimeError("koneksi putus")
                if outer.status_response is None:
                    err = RuntimeError("404")
                    err.api_response_dict = {"status_code": "404"}
                    raise err
                return dict(outer.status_response, order_id=outer.status_response.get("order_id", order_id))

        self.transactions = _Tx()

    def create_transaction(self, params):
        if self.fail:
            raise RuntimeError("Midtrans API is returning API error ... server_key=SB-Mid-server-RAHASIA")
        self.created.append(params)
        return {"token": f"tok-{len(self.created)}", "redirect_url": "https://app.sandbox.midtrans.com/x"}


@pytest.fixture()
def mt(shop, monkeypatch):  # noqa: F811
    app, ids, size_id = shop
    app.config.update(MIDTRANS_SERVER_KEY="SB-Mid-server-uji", MIDTRANS_CLIENT_KEY="SB-Mid-client-uji")
    fake = FakeSnap()
    monkeypatch.setattr(gw, "_snap", lambda: fake)
    return app, ids, size_id, fake


def _order_midtrans(app, client, size_id, qty=2):
    client.post("/keranjang/tambah", data={"product_size_id": size_id, "quantity": qty, "next": "/produk"})
    response = client.post("/checkout", data={**ADDRESS, "method": "midtrans"})
    assert "/bayar" in response.headers["Location"], response.headers["Location"]
    return response.headers["Location"].split("/")[2]


def _settle(fake, number, amount, status="settlement"):
    fake.status_response = {"order_id": number, "transaction_status": status, "gross_amount": f"{amount}.00",
                            "payment_type": "bank_transfer", "transaction_id": "abc-123", "fraud_status": "accept"}


# ---------- gateway ----------

@pytest.mark.parametrize("status,fraud,expected", [
    ("settlement", None, "paid"), ("capture", "accept", "paid"), ("capture", "challenge", "challenge"),
    ("pending", None, "pending"), ("expire", None, "failed"), ("cancel", None, "failed"),
    ("deny", None, "failed"), ("failure", None, "failed"), ("aneh", None, "pending"),
])
def test_map_status(status, fraud, expected):
    assert gw.map_status({"transaction_status": status, "fraud_status": fraud}) == expected


def test_order_number_aneh_ditolak(shop):  # noqa: F811
    app, _, _ = shop
    with app.app_context():
        for bad in ["../v2/x", "PRN-1234", "PRN-ABCDEF/../../", ""]:
            with pytest.raises(gw.GatewayError):
                gw.get_status(bad)


def test_requests_selalu_pakai_timeout(monkeypatch):
    seen = {}
    monkeypatch.setattr(gw.requests, "request", lambda method, url, **kw: seen.update(kw) or "ok")
    gw._RequestsWithTimeout().request("get", "https://contoh")
    assert seen["timeout"] == gw.TIMEOUT


# ---------- alur ----------

def test_tanpa_kunci_metode_midtrans_tidak_ada(shop):  # noqa: F811
    app, ids, size_id = shop
    app.config.update(MIDTRANS_SERVER_KEY="", MIDTRANS_CLIENT_KEY="")
    budi = _client(app, ids["budi"])
    budi.post("/keranjang/tambah", data={"product_size_id": size_id, "quantity": 1, "next": "/produk"})
    assert "midtrans" not in budi.get("/checkout").get_data(as_text=True).lower()
    budi.post("/checkout", data={**ADDRESS, "method": "midtrans"})
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(Order.id))) == 0  # pilihan tidak valid


def test_token_nominal_dari_server_dan_dipakai_ulang(mt):
    app, ids, size_id, fake = mt
    budi = _client(app, ids["budi"])
    number = _order_midtrans(app, budi, size_id, qty=2)
    payment = _get(app, Payment, method="midtrans")
    assert payment.status == "pending" and payment.proof_filename is None

    page = budi.get(f"/pesanan/{number}/bayar")
    # CSP dipecah per direktif; sumber dicek sebagai item utuh (bukan potongan teks)
    csp = dict(part.strip().split(" ", 1) for part in page.headers["Content-Security-Policy"].split(";"))
    assert csp["script-src"].split() == ["'self'", "https://app.sandbox.midtrans.com"]
    assert csp["frame-src"].split() == ["https://app.sandbox.midtrans.com", "https://api.sandbox.midtrans.com"]
    assert all("unsafe-inline" not in value for value in csp.values())
    assert "SB-Mid-server" not in page.get_data(as_text=True)

    r1 = budi.post(f"/pesanan/{number}/midtrans/token", json={"amount": 100})  # nominal palsu diabaikan
    r2 = budi.post(f"/pesanan/{number}/midtrans/token")
    assert r1.get_json()["token"] == r2.get_json()["token"] == "tok-1"
    assert len(fake.created) == 1
    params = fake.created[0]
    assert params["transaction_details"] == {"order_id": number, "gross_amount": 3_000_000}
    assert sum(i["price"] * i["quantity"] for i in params["item_details"]) == 3_000_000

    # Upload bukti manual tidak berlaku untuk pesanan Midtrans
    import io
    budi.post(f"/pesanan/{number}/bayar", data={"proof": (io.BytesIO(b"x"), "a.jpg")}, content_type="multipart/form-data")
    assert _get(app, Payment, method="midtrans").proof_filename is None


def test_error_midtrans_tidak_bocor(mt):
    app, ids, size_id, fake = mt
    budi = _client(app, ids["budi"])
    number = _order_midtrans(app, budi, size_id)
    fake.fail = True
    response = budi.post(f"/pesanan/{number}/midtrans/token")
    assert response.status_code == 502
    assert "RAHASIA" not in response.get_data(as_text=True)


def test_pesanan_orang_lain_404(mt):
    app, ids, size_id, _ = mt
    number = _order_midtrans(app, _client(app, ids["budi"]), size_id)
    sari = _client(app, ids["sari"])
    assert sari.post(f"/pesanan/{number}/midtrans/token").status_code == 404
    assert sari.post(f"/pesanan/{number}/midtrans/cek").status_code == 404


def test_lunas_hanya_dari_server_dan_nominal_cocok(mt):
    app, ids, size_id, fake = mt
    budi = _client(app, ids["budi"])
    number = _order_midtrans(app, budi, size_id)

    fake.status_response = None
    budi.post(f"/pesanan/{number}/midtrans/cek")
    assert _get(app, Order, order_number=number).status == "pending_payment"

    _settle(fake, number, 100)  # nominal tidak cocok
    budi.post(f"/pesanan/{number}/midtrans/cek")
    assert _get(app, Order, order_number=number).status == "pending_payment"

    _settle(fake, number, 3_000_000)
    budi.post(f"/pesanan/{number}/midtrans/cek")
    order, payment = _get(app, Order, order_number=number), _get(app, Payment, method="midtrans")
    assert order.status == "paid" and order.paid_at is not None
    assert payment.status == "verified" and payment.gateway_status == "settlement" and payment.verified_by is None


def test_kedaluwarsa_membatalkan_dan_mengembalikan_stok(mt):
    app, ids, size_id, fake = mt
    budi = _client(app, ids["budi"])
    number = _order_midtrans(app, budi, size_id, qty=3)
    with app.app_context():
        assert db.session.get(ProductSize, size_id).stock == 0
    _settle(fake, number, 4_500_000, status="expire")
    budi.post(f"/pesanan/{number}/midtrans/cek")
    assert _get(app, Order, order_number=number).status == "cancelled"
    assert _get(app, Payment, method="midtrans").status == "rejected"
    with app.app_context():
        assert db.session.get(ProductSize, size_id).stock == 3


def test_batal_ditahan_selama_transaksi_berjalan(mt):
    app, ids, size_id, fake = mt
    budi = _client(app, ids["budi"])
    number = _order_midtrans(app, budi, size_id)
    budi.post(f"/pesanan/{number}/midtrans/token")

    fake.status_response = None  # token baru dibuat, belum memilih metode
    budi.post(f"/pesanan/{number}/batal")
    assert _get(app, Order, order_number=number).status == "pending_payment"

    _settle(fake, number, 3_000_000, status="pending")  # VA dibuat, belum dibayar
    budi.post(f"/pesanan/{number}/batal")
    assert _get(app, Order, order_number=number).status == "pending_payment"

    fake.status_response = None  # token sudah kedaluwarsa
    with app.app_context():
        payment = db.session.execute(db.select(Payment).filter_by(method="midtrans")).scalar_one()
        payment.uploaded_at = now_utc() - timedelta(minutes=gw.SNAP_EXPIRY_MINUTES + 1)
        db.session.commit()
    budi.post(f"/pesanan/{number}/batal")
    assert _get(app, Order, order_number=number).status == "cancelled"


def test_admin_antrean_dan_cek_status(mt):
    app, ids, size_id, fake = mt
    number = _order_midtrans(app, _client(app, ids["budi"]), size_id)
    admin = _client(app, ids["admin"])
    assert number not in admin.get("/admin/pembayaran").get_data(as_text=True)
    assert number in admin.get("/admin/pembayaran?status=midtrans").get_data(as_text=True)

    payment = _get(app, Payment, method="midtrans")
    admin.post(f"/admin/pembayaran/{payment.id}/terima")  # admin tidak bisa "menerima" pembayaran Midtrans
    assert _get(app, Payment, id=payment.id).status == "pending"

    _settle(fake, number, 3_000_000)
    admin.post(f"/admin/pembayaran/{payment.id}/midtrans")
    assert _get(app, Order, order_number=number).status == "paid"
    assert _client(app, ids["budi"]).post(f"/admin/pembayaran/{payment.id}/midtrans").status_code == 403


def test_csrf_wajib_token(mt):
    app, ids, size_id, _ = mt
    budi = _client(app, ids["budi"])
    number = _order_midtrans(app, budi, size_id)
    app.config["WTF_CSRF_ENABLED"] = True
    try:
        assert budi.post(f"/pesanan/{number}/midtrans/token").status_code == 400
        assert budi.post(f"/pesanan/{number}/midtrans/cek").status_code == 400
    finally:
        app.config["WTF_CSRF_ENABLED"] = False
