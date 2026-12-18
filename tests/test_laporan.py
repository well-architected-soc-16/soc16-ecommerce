"""Laporan transaksi admin #78: hak akses, rentang tanggal, angka dari server, export CSV aman."""
import csv
import io
from datetime import datetime, timedelta, timezone

import pytest

from audit import WIB
from extensions import db
from models import AuditLog, Order, Payment, User
from tests.test_checkout import _client, _get, _jpeg, _order, _upload, shop  # noqa: F401


def _paid(app, ids, size_id, qty=1):
    budi, admin = _client(app, ids["budi"]), _client(app, ids["admin"])
    number = _order(app, budi, size_id, qty=qty)
    _upload(budi, number, _jpeg())
    payment = _get(app, Payment, order_id=_get(app, Order, order_number=number).id)
    admin.post(f"/admin/pembayaran/{payment.id}/terima")
    assert _get(app, Order, order_number=number).status == "paid"
    return number


def _rows(response):
    text = response.get_data(as_text=True)
    assert text.startswith("\ufeff")
    return list(csv.reader(io.StringIO(text[1:])))


def test_hanya_admin(shop):  # noqa: F811
    app, ids, _ = shop
    assert "/login" in _client(app).get("/admin/laporan").headers["Location"]
    assert _client(app, ids["budi"]).get("/admin/laporan").status_code == 403
    assert _client(app, ids["budi"]).get("/admin/laporan/export.csv").status_code == 403
    response = _client(app, ids["admin"]).get("/admin/laporan")
    assert response.status_code == 200 and response.headers["Cache-Control"] == "private, no-store"


def test_hanya_pesanan_lunas_dihitung(shop):  # noqa: F811
    app, ids, size_id = shop
    paid = _paid(app, ids, size_id, qty=2)
    pending = _order(app, _client(app, ids["budi"]), size_id, qty=1)  # belum bayar: tidak dihitung
    admin = _client(app, ids["admin"])
    html = admin.get("/admin/laporan?rentang=hari-ini").get_data(as_text=True)
    total = _get(app, Order, order_number=paid).total_amount
    assert paid in html and pending not in html
    assert ("Rp " + f"{total:,.0f}".replace(",", ".")) in html
    assert "2 pasang" in html

    rows = _rows(admin.get("/admin/laporan/export.csv?rentang=hari-ini"))
    assert rows[0][1] == "No. pesanan"
    numbers = [r[1] for r in rows[1:] if r and r[0] != "Total periode"]
    assert numbers == [paid]
    assert rows[-1][0] == "Total periode" and float(rows[-1][7]) == float(total)


@pytest.mark.parametrize("query", [
    "dari=abc&sampai=xyz", "dari=2026-13-40&sampai=2026-01-01", "dari=1900-01-01&sampai=2026-12-01",
    "rentang=semua'--", "dari=2026-12-01", "page=999", "page=-5", "dari=2026-12-10&sampai=2026-12-01",
])
def test_input_aneh_tetap_200(shop, query):  # noqa: F811
    app, ids, _ = shop
    admin = _client(app, ids["admin"])
    assert admin.get(f"/admin/laporan?{query}").status_code == 200
    assert admin.get(f"/admin/laporan/export.csv?{query}").status_code == 200


def test_rentang_dibatasi_dan_ditukar(shop):  # noqa: F811
    app, ids, _ = shop
    admin = _client(app, ids["admin"])
    response = admin.get("/admin/laporan/export.csv?dari=2020-01-01&sampai=2026-12-01")  # 366 hari inklusif
    assert 'laporan-pururuna-20251201-20261201.csv' in response.headers["Content-Disposition"]
    response = admin.get("/admin/laporan/export.csv?dari=2026-12-10&sampai=2026-12-01")
    assert 'laporan-pururuna-20261201-20261210.csv' in response.headers["Content-Disposition"]


def test_csv_aman_formula_dan_audit(shop):  # noqa: F811
    app, ids, size_id = shop
    with app.app_context():
        db.session.get(User, ids["budi"]).name = "=HYPERLINK(\"http://evil\",\"klik\")"
        db.session.commit()
    _paid(app, ids, size_id)
    admin = _client(app, ids["admin"])
    response = admin.get("/admin/laporan/export.csv?rentang=hari-ini")
    assert response.headers["Content-Type"].startswith("text/csv")
    assert response.headers["Cache-Control"] == "private, no-store"
    customer_cells = [r[2] for r in _rows(response)[1:] if r and r[0] != "Total periode"]
    assert customer_cells and all(c.startswith("'=") for c in customer_cells)
    with app.app_context():
        log = db.session.execute(db.select(AuditLog).filter_by(event="report_exported")).scalars().all()
    assert len(log) == 1 and log[0].detail["rows"] == 1 and log[0].detail["format"] == "csv"


def test_tanggal_bayar_wib(shop):  # noqa: F811
    """Dibayar 23:30 WIB tanggal 1 masuk tanggal 1, bukan tanggal 2 (UTC) atau sebaliknya."""
    app, ids, size_id = shop
    number = _paid(app, ids, size_id)
    paid_at = datetime(2026, 11, 1, 23, 30, tzinfo=WIB).astimezone(timezone.utc)
    with app.app_context():
        order = db.session.execute(db.select(Order).filter_by(order_number=number)).scalar_one()
        order.paid_at = paid_at
        order.payment.verified_at = paid_at
        db.session.commit()
    admin = _client(app, ids["admin"])
    assert number in admin.get("/admin/laporan?dari=2026-11-01&sampai=2026-11-01").get_data(as_text=True)
    assert number not in admin.get("/admin/laporan?dari=2026-11-02&sampai=2026-11-02").get_data(as_text=True)
    assert number not in admin.get("/admin/laporan?dari=2026-10-31&sampai=2026-10-31").get_data(as_text=True)


def test_tanpa_style_inline(shop):  # noqa: F811
    app, ids, size_id = shop
    _paid(app, ids, size_id)
    html = _client(app, ids["admin"]).get("/admin/laporan?rentang=30-hari").get_data(as_text=True)
    assert "style=" not in html and "<script>" not in html
    assert "Laporan Transaksi" in _client(app, ids["admin"]).get("/admin/").get_data(as_text=True)
